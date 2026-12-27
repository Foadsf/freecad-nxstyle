# SPDX-License-Identifier: LGPL-2.1-or-later
"""First-class STEP & Siemens NX .prt Open, Feature Recognition, and Save-Back UI.

- NXStyle_OpenCADFile: unified open dialog for .step, .stp, .prt, .x_b, .x_t, .FCStd
  routing directly through NX-Style's parametric STEP and clean-room NX .prt handlers.
- NXStyle_RecognizeFeatures: analytical B-rep Feature Recognition dialog inspecting any
  solid (STEP / .prt / Part::Feature) and rebuilding a verified DoF-0 PartDesign Body
  driven by the Expressions spreadsheet.
- NXStyle_SaveBackSTEP: atomic save-back to dual-model parametric STEP (ISO 10303-42 +
  55/108) targeting the opened .step file directly (or <stem>.step beside an opened .prt).
"""

from __future__ import annotations

import os
from pathlib import Path

from . import feature_rec_core
from .qt import QtWidgets

UNIFIED_FILTER = (
    "All CAD Parts (*.step *.stp *.prt *.x_b *.x_t *.FCStd);;"
    "STEP (*.step *.stp);;"
    "Siemens NX & Parasolid (*.prt *.x_b *.x_t *.xmt_bin *.xmt_txt);;"
    "FreeCAD (*.FCStd);;"
    "All files (*)"
)


class FeatureRecognitionDialog(QtWidgets.QDialog):
    """Inspect recognized analytical B-rep features and optionally rebuild a parametric Body."""

    def __init__(self, label: str, plan: feature_rec_core.RecognitionPlan, on_rebuild=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXFeatureRecognitionDialog")
        self.setWindowTitle(f"Recognize Parametric Features: {label}")
        self.resize(560, 380)
        self.plan = plan
        self._on_rebuild = on_rebuild
        self.rebuilt_result = None

        lay = QtWidgets.QVBoxLayout(self)
        hdr = QtWidgets.QLabel(f"Solid: {label}   ({plan.summary_line()})")
        lay.addWidget(hdr)

        self.report = QtWidgets.QPlainTextEdit(plan.to_report())
        self.report.setObjectName("nxFeatureRecReport")
        self.report.setReadOnly(True)
        lay.addWidget(self.report)

        bar = QtWidgets.QHBoxLayout()
        self.rebuild_btn = QtWidgets.QPushButton("Rebuild Parametric Body + Expressions")
        self.rebuild_btn.setObjectName("nxFeatureRecRebuild")
        self.rebuild_btn.setEnabled(plan.can_rebuild_parametric)
        self.rebuild_btn.clicked.connect(self._do_rebuild)
        bar.addWidget(self.rebuild_btn)
        bar.addStretch()
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

    def _do_rebuild(self):
        if self._on_rebuild is None:
            return
        try:
            res = self._on_rebuild()
            self.rebuilt_result = res
            self.report.appendPlainText(
                f"\nRebuilt '{res['body'].Label}' with {len(res['parameters'])} parameter(s): "
                f"{', '.join(res['parameters'])}\n"
                f"Verified: original={res['original_volume_mm3']:.4f} mm^3, "
                f"rebuilt={res['rebuilt_volume_mm3']:.4f} mm^3, "
                f"diff={res['diff_mm3']:.6f} mm^3 ({100.0 * res['rel_err']:.5f}%)"
            )
            self.rebuild_btn.setEnabled(False)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Recognize Features", str(exc))


class OpenCADFileCommand:
    def GetResources(self):
        return {
            "MenuText": "Open STEP / NX Part",
            "ToolTip": "Open a STEP (.step/.stp), Siemens NX (.prt), Parasolid (.x_b/.x_t), or FreeCAD (.FCStd) file as an editable parametric part",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import nx_prt_import, step_import

        parent = Gui.getMainWindow()
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent, "Open CAD Part (STEP / NX .prt / FreeCAD)", "", UNIFIED_FILTER
        )
        if not path or not os.path.isfile(path):
            return None
        ext = Path(path).suffix.lower()
        try:
            if ext in (".step", ".stp"):
                return step_import.open(path)
            if ext in (".prt", ".x_b", ".x_t", ".xmt_bin", ".xmt_txt"):
                return nx_prt_import.open(path)
            return App.openDocument(path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Open CAD Part", str(exc))
            return None


class SaveBackSTEPCommand:
    def GetResources(self):
        return {
            "MenuText": "Save to STEP (Parametric)",
            "ToolTip": "Save the active part back to STEP (dual-model ISO 10303-42 B-rep + ISO 10303-55/108 parametric history and expressions)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import step_import
        from .commands import show_information

        doc = App.ActiveDocument
        parent = Gui.getMainWindow()
        default_path = step_import.default_step_save_path(doc)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            parent, "Save to Parametric STEP", default_path, "STEP (*.step *.stp)"
        )
        if not path:
            return None
        try:
            saved_path, msg = step_import.save_back_step(doc, path)
            show_information(msg)
            return saved_path
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Save to STEP", str(exc))
            return None


class RecognizeFeaturesCommand:
    def GetResources(self):
        return {
            "MenuText": "Recognize Features",
            "ToolTip": "Recognize analytical stock, holes, counterbores, pockets, and blends on a STEP or .prt solid and rebuild a parametric Body + Expressions",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import feature_rec_occt

        doc = App.ActiveDocument
        parent = Gui.getMainWindow()
        sel = Gui.Selection.getSelection()
        target = None
        for obj in sel:
            if hasattr(obj, "Shape") and not obj.Shape.isNull() and obj.Shape.Solids:
                target = obj
                break
        if target is None:
            for obj in reversed(doc.Objects):
                if (
                    hasattr(obj, "Shape")
                    and not obj.Shape.isNull()
                    and obj.Shape.Solids
                    and (getattr(obj, "ViewObject", None) is None or obj.ViewObject.Visibility)
                ):
                    target = obj
                    break
        if target is None:
            QtWidgets.QMessageBox.information(parent, "Recognize Features", "No solid body found in the active document.")
            return None

        plan = feature_rec_occt.analyze_shape(target.Shape)
        dlg = FeatureRecognitionDialog(
            target.Label,
            plan,
            on_rebuild=lambda: feature_rec_occt.rebuild_parametric_body(doc, target, plan),
            parent=parent,
        )
        dlg.exec()
        return dlg.rebuilt_result


COMMANDS = {
    "NXStyle_OpenCADFile": OpenCADFileCommand(),
    "NXStyle_SaveBackSTEP": SaveBackSTEPCommand(),
    "NXStyle_RecognizeFeatures": RecognizeFeaturesCommand(),
}
