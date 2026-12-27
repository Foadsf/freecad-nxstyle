# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX 3D Model Compare & Revision Diff: exact OCCT boolean symmetric difference + visual overlay."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import geomcheck
from . import model_compare_core as core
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


class ModelCompareDialog(QtWidgets.QDialog):
    def __init__(self, doc, old_obj, new_obj, parent=None):
        super().__init__(parent)
        self.setObjectName("NXModelCompareDialog")
        self.setWindowTitle("3D Model Compare (Revision Diff)")
        self.resize(580, 380)
        self._doc = doc
        self._old = old_obj
        self._new = new_obj
        self._last_report = None

        lay = QtWidgets.QVBoxLayout(self)
        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output, 1)

        row = QtWidgets.QHBoxLayout()
        btn_show = QtWidgets.QPushButton("Show 3D Diff Overlay")
        btn_show.clicked.connect(self._run_overlay)
        row.addWidget(btn_show)
        btn_clr = QtWidgets.QPushButton("Clear Overlay")
        btn_clr.clicked.connect(lambda: clear_compare_overlay(self._doc))
        row.addWidget(btn_clr)
        btn_copy = QtWidgets.QPushButton("Copy Markdown")
        btn_copy.clicked.connect(self._copy)
        row.addWidget(btn_copy)
        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)
        self._run_overlay()

    def _run_overlay(self):
        try:
            report, solids = compare_shapes(self._old.Shape, self._new.Shape, self._old.Label, self._new.Label)
            self._last_report = report
            show_compare_overlay(self._doc, solids)
            self.output.setPlainText(core.format_compare_markdown(report))
        except Exception as exc:
            self.output.setPlainText(f"Model Compare error: {exc}")

    def _copy(self):
        if self._last_report:
            QtWidgets.QApplication.clipboard().setText(core.format_compare_markdown(self._last_report))


class ModelCompareCommand:
    def GetResources(self):
        return {
            "MenuText": "Model Compare (3D Diff)",
            "ToolTip": "Compare two solid bodies or revisions via exact OCCT boolean symmetric difference (Green=Added, Red=Removed)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        sel = [o for o in Gui.Selection.getSelection() if getattr(o, "Shape", None) and o.Shape.Solids]
        if len(sel) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Model Compare: select two solid bodies (Old Rev first, New Rev second)", 4000
            )
            return None
        dlg = ModelCompareDialog(App.ActiveDocument, sel[0], sel[1], parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


COMMANDS = {
    "NXStyle_ModelCompare": ModelCompareCommand(),
}
