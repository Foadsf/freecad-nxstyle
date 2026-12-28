# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX 3D Model Compare & Revision Diff: exact OCCT boolean symmetric difference + visual overlay."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import geomcheck, modeless
from . import model_compare_core as core
from .body_dialog import SLOW, BodyDialog, Command, picked
from .qt import QtWidgets

DIFF_GROUP = "NXModelCompareOverlay"


def _face_signatures(shape) -> list[core.FaceSignature]:
    out = []
    for idx, f in enumerate(shape.Faces, start=1):
        c = f.CenterOfMass
        out.append(core.FaceSignature(
            name=f"Face{idx}",
            surface_type=f.Surface.__class__.__name__,
            area=float(f.Area),
            centroid=(float(c.x), float(c.y), float(c.z)),
        ))
    return out


def compare_shapes(old_shape, new_shape, old_label: str = "Rev A", new_label: str = "Rev B") -> tuple[dict, dict]:
    """Compute exact OCCT boolean diff solids (added, removed, common) and revision metrics."""
    if old_shape is None or old_shape.isNull() or not old_shape.Solids:
        raise ValueError("Reference (old) object has no valid solid")
    if new_shape is None or new_shape.isNull() or not new_shape.Solids:
        raise ValueError("Modified (new) object has no valid solid")

    added = new_shape.cut(old_shape)
    removed = old_shape.cut(new_shape)
    common = new_shape.common(old_shape)

    added_vol = float(added.Volume) if not added.isNull() and added.Solids else 0.0
    removed_vol = float(removed.Volume) if not removed.isNull() and removed.Solids else 0.0
    common_vol = float(common.Volume) if not common.isNull() and common.Solids else 0.0

    b1 = geomcheck.exact_box(old_shape)
    b2 = geomcheck.exact_box(new_shape)
    bbox_delta = max(
        abs(b1.XMin - b2.XMin), abs(b1.YMin - b2.YMin), abs(b1.ZMin - b2.ZMin),
        abs(b1.XMax - b2.XMax), abs(b1.YMax - b2.YMax), abs(b1.ZMax - b2.ZMax),
    )
    c1 = old_shape.CenterOfGravity
    c2 = new_shape.CenterOfGravity

    vol_summary = core.summarize_volume_diff(
        old_vol=float(old_shape.Volume),
        new_vol=float(new_shape.Volume),
        added_vol=added_vol,
        removed_vol=removed_vol,
        common_vol=common_vol,
        old_com=(float(c1.x), float(c1.y), float(c1.z)),
        new_com=(float(c2.x), float(c2.y), float(c2.z)),
        bbox_delta_mm=float(bbox_delta),
    )
    faces_diff = core.match_faces(_face_signatures(old_shape), _face_signatures(new_shape))
    report = {
        "old_label": old_label,
        "new_label": new_label,
        "volume": vol_summary,
        "faces": faces_diff,
    }
    solids = {"added": added, "removed": removed, "common": common}
    return report, solids


def clear_compare_overlay(doc) -> bool:
    if doc is None:
        return False
    grp = doc.getObject(DIFF_GROUP)
    if grp is None:
        return False
    for child in list(getattr(grp, "Group", ())):
        try:
            doc.removeObject(child.Name)
        except Exception:
            pass
    doc.removeObject(grp.Name)
    doc.recompute()
    return True


def show_compare_overlay(doc, solids: dict) -> object:
    """Create color-coded 3D diff solids in ``NXModelCompareOverlay`` (Green=Added, Red=Removed, Grey=Common)."""
    clear_compare_overlay(doc)
    grp = doc.addObject("App::DocumentObjectGroup", DIFF_GROUP)
    grp.Label = "Model Compare Diff"
    specs = (
        ("Diff_Added", "Added Material (+)", solids.get("added"), (0.15, 0.78, 0.35), 0),
        ("Diff_Removed", "Removed Material (-)", solids.get("removed"), (0.88, 0.18, 0.18), 0),
        ("Diff_Common", "Unchanged Core", solids.get("common"), (0.65, 0.68, 0.72), 75),
    )
    for name, label, shape, rgb, transp in specs:
        if shape is None or shape.isNull() or not shape.Solids or shape.Volume <= 1e-6:
            continue
        feat = doc.addObject("Part::Feature", name)
        feat.Label = label
        feat.Shape = shape
        vo = getattr(feat, "ViewObject", None)
        if vo is not None:
            vo.ShapeColor = rgb
            vo.Transparency = transp
        grp.addObject(feat)
    doc.recompute()
    return grp


def shape_in_file(path):
    """The solids of another revision, from a FreeCAD, STEP, IGES or BREP file. A document this opens is closed again."""
    import os

    import Part
    if os.path.splitext(path)[1].lower() != ".fcstd":
        shape = Part.read(path)
        if not shape.Solids:
            raise ValueError(f"{os.path.basename(path)} has no solid body.")
        return shape
    from . import body_dialog
    there = os.path.normcase(os.path.abspath(path))
    doc = next((d for d in App.listDocuments().values() if d.FileName and os.path.normcase(os.path.abspath(d.FileName)) == there), None)
    active, opened = App.ActiveDocument, doc is None
    if opened:
        doc = App.openDocument(path, hidden=True)
    try:
        shapes = [t.shape.copy() for t in body_dialog.bodies(doc)]
    finally:
        if opened:
            App.closeDocument(doc.Name)
            if active is not None:
                App.setActiveDocument(active.Name)
    if not shapes:
        raise ValueError(f"{os.path.basename(path)} shows no solid body.")
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


ADDED, REMOVED, SAME = (0.15, 0.75, 0.30), (0.90, 0.18, 0.18), (0.72, 0.75, 0.79)


class ModelCompareDialog(BodyDialog):
    """The changed body against a reference: another body in the document, or a file with an earlier revision."""

    NAME, TITLE = "NXModelCompareDialog", "Model Compare"
    HEAD = ("Change", "Volume or area", "Size (mm)", "Where")

    def settings(self, form):
        self.reference = None                              # (label, shape, Target or None)
        self.hidden = None
        row = QtWidgets.QHBoxLayout()
        self.pick_reference = QtWidgets.QPushButton("Select Reference", self)
        self.pick_reference.setObjectName("nxCompareReference")
        self.pick_reference.setCheckable(True)
        self.pick_reference.setAutoDefault(False)
        self.pick_reference.toggled.connect(self._pick_other)
        row.addWidget(self.pick_reference)
        self.button(row, "From File\u2026", self._from_file)
        self.reference_name = QtWidgets.QLabel(self)
        self.reference_name.setObjectName("nxCompareReferenceName")
        row.addWidget(self.reference_name, 1)
        form.addRow(row)
        self.own = QtWidgets.QCheckBox("Compare each in its own coordinates, wherever they stand", self)
        self.own.toggled.connect(self.later)
        form.addRow(self.own)

    def buttons(self, row):
        self.keep = self.button(row, "Keep as Bodies", self._keep)
        self.keep.setToolTip("Put the added, removed and unchanged material in the document")

    def set_reference(self, target=None, label="", shape=None):
        self._restore()
        self.reference = (target.label, target.shape, target) if target is not None else (label, shape, None)
        self.reference_name.setText(self.reference[0])
        self.pick_reference.setChecked(False)
        now = self.target.again() if self.target is not None else None      # it may just have moved
        if now is not None and not self.own.isChecked():
            # side by side they have nothing in common, which is never what is asked
            if not self.reference[1].BoundBox.intersect(now.shape.BoundBox):
                self.own.setChecked(True)
        self.run()

    def _pick_other(self, on):
        if on:
            self.pick.setChecked(False)
            self._look.start()

    def _picking(self, on):
        if on:
            self.pick_reference.setChecked(False)
        super()._picking(on)

    def _selected(self):
        if not self.pick_reference.isChecked():
            super()._selected()
            if self.target is not None and self.reference is None and not self.pick.isChecked():
                self.pick_reference.setChecked(True)
            return
        for target in reversed(picked()):
            if self.target is None or target.key() != self.target.key():
                Gui.Selection.clearSelection()
                self.set_reference(target)
                return

    def _from_file(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Reference Part", "", "Parts (*.FCStd *.step *.stp *.iges *.igs *.brep *.brp);;All files (*)")
        if path:
            self.load(path)

    def load(self, path):
        import os
        try:
            self.set_reference(label=os.path.basename(path), shape=shape_in_file(path))
        except Exception as e:
            self.message.setText(str(e))

    def _changed(self):
        other = self.reference[2] if self.reference is not None else None
        now = other.again() if other is not None else None
        if now is not None and not now.shape.isSame(other.shape) and self.took <= SLOW:
            self.reference = (now.label, now.shape, now)
            self.later()
            return
        super()._changed()

    def analyse(self, target):
        if self.reference is None:
            raise ValueError("Select the reference to compare it with, or take it from a file.")
        label, shape, other = self.reference
        if other is not None:
            now = other.again()
            if now is None:
                raise ValueError(f"{label} is gone: select another reference.")
            shape = now.shape
        new, place = target.shape, None
        if self.own.isChecked():
            place = new.Placement
            shape, new = shape.copy(), new.copy()
            shape.Placement = new.Placement = App.Placement()
        report, solids = compare_shapes(shape, new, label, target.label)
        if place is not None:
            for s in (*solids.values(), shape):
                s.Placement = place.multiply(s.Placement)
        report["solids"], report["reference"] = solids, shape
        return report

    def rows(self, r):
        out = []
        for key, word in (("added", "Material added"), ("removed", "Material removed")):
            for i, s in enumerate(sorted(r["solids"][key].Solids, key=lambda s: -s.Volume)):
                b = s.BoundBox
                out.append(((word, float(s.Volume), f"{b.XLength:.2f} x {b.YLength:.2f} x {b.ZLength:.2f}",
                             "(%.2f, %.2f, %.2f)" % tuple(b.Center)), f"{key}:{i}"))
        for name in r["faces"]["added"]:
            f = self.target.element(name)
            out.append((("Face new or changed", float(f.Area), type(f.Surface).__name__, name), name))
        return out

    def shape_at(self, place):
        key, _, i = place.partition(":")
        if i:
            return sorted(self.result["solids"][key].Solids, key=lambda s: -s.Volume)[int(i)]
        return super().shape_at(place)

    def summary(self, r):
        v, f = r["volume"], r["faces"]
        if v["identical"]:
            return f"The same as {r['old_label']}."
        return (f"{v['added_volume_mm3']:.3f} mm\u00b3 added, {v['removed_volume_mm3']:.3f} mm\u00b3 removed against {r['old_label']}: "
                f"{v['net_delta_mm3']:+.3f} mm\u00b3 in all, {v['iou_overlap_pct']:.2f} % in common. The centre moved "
                f"{v['com_shift_mm']:.3f} mm. {len(f['unchanged'])} faces unchanged, {len(f['added'])} new or changed, "
                f"{len(f['removed'])} gone or changed.")

    def paint(self, target, r):
        import numpy as np
        from .body_mesh import Mesh
        other = self.reference[2]
        if other is not None and self.hidden is None:      # it would show through the changes
            obj = other.again().obj
            if obj.Visibility and not self.own.isChecked():
                obj.Visibility = False
                self.hidden = (obj.Document.Name, obj.Name)
        points, triangles, colours, base = [], [], [], 0
        for key, colour in (("common", SAME), ("added", ADDED), ("removed", REMOVED)):
            shape = r["solids"][key]
            if not shape.Faces or not shape.Solids:
                continue
            m = Mesh(shape)
            points.append(m.points)
            triangles.append(m.triangles + base)
            colours.append(np.tile(np.array(colour), (len(m.triangles), 1)))
            base += len(m.points)
        if points:
            self.overlay.faces(np.concatenate(points), np.concatenate(triangles), np.concatenate(colours), each="triangle")
        self.legend.show_stops([("unchanged", SAME), ("added", ADDED), ("removed", REMOVED)], blended=False)

    def _restore(self):
        if self.hidden is None:
            return
        doc = App.listDocuments().get(self.hidden[0])
        obj = doc.getObject(self.hidden[1]) if doc is not None else None
        if obj is not None:
            obj.Visibility = True
        self.hidden = None

    def _leave(self):
        self._restore()
        super()._leave()

    def _keep(self):
        if self.result is None:
            return
        doc = App.getDocument(self.document)
        doc.openTransaction("Model Compare")
        try:
            show_compare_overlay(doc, self.result["solids"])
        except Exception as e:
            doc.abortTransaction()
            self.message.setText(str(e))
            return
        doc.commitTransaction()
        self.message.setText("The differences are in the document, in the group Model Compare Diff.")

    def report(self):
        return core.format_compare_markdown(self.result)


class ModelCompareCommand(Command):
    def Activated(self):
        chosen = picked()
        Gui.Selection.clearSelection()
        doc = App.ActiveDocument
        name = ModelCompareDialog.NAME
        dialog = modeless.show(name, lambda parent: ModelCompareDialog(doc.Name, None, parent), doc.Name)
        if len(chosen) > 1:
            dialog.set_target(chosen[1])
            dialog.set_reference(chosen[0])
            if len(chosen) > 2:
                dialog.message.setText("The first two selected are compared.")
        elif chosen:
            dialog.set_target(chosen[0])
            dialog.pick_reference.setChecked(True)
        return dialog


COMMANDS = {
    "NXStyle_ModelCompare": ModelCompareCommand(
        ModelCompareDialog, "Model Compare (3D Diff)",
        "Compare a body with another one, or with an earlier revision in a file: what was added, what was removed and which faces changed"),
}
