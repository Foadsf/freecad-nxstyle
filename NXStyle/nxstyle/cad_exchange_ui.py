# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP, NX, JT and Parasolid: Open, Feature Recognition, and Save-Back UI.

- NXStyle_OpenCADFile: one open dialog for STEP, NX, Parasolid, JT, PLM XML and FreeCAD files,
  through ``step_import`` and ``nx_prt_import``.
- NXStyle_RecognizeFeatures: analytical B-rep Feature Recognition dialog inspecting any
  solid (STEP / .prt / Part::Feature) and rebuilding a verified DoF-0 PartDesign Body
  driven by the Expressions spreadsheet.
- NXStyle_SaveBackCAD: writes the edited document back to the Parasolid, JT or PLM XML file it
  came from; a .prt gets a Parasolid file beside it (``exchange_write``).
- NXStyle_SaveBackSTEP: atomic save-back to dual-model parametric STEP (ISO 10303-42 +
  55/108) targeting the opened .step file directly (or <stem>.step beside an opened .prt).
"""

from __future__ import annotations

import os
from pathlib import Path

from . import exchange_read, feature_rec_core
from .qt import QtCore, QtWidgets

UNIFIED_FILTER = (
    f"All CAD Files (*.step *.stp {' '.join('*' + e for e in exchange_read.EXTENSIONS)} *.FCStd);;"
    "STEP (*.step *.stp);;"
    + "".join(f"{name} ({' '.join('*' + e for e in group)});;" for name, group in exchange_read.FILTERS) +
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
            self.report.appendPlainText(f"\nNot rebuilt: {exc}")


class OpenCADFileCommand:
    def GetResources(self):
        return {
            "MenuText": "Open STEP, NX or JT",
            "ToolTip": "Open a STEP, Siemens NX (.prt), Parasolid (.x_t, .x_b), JT, PLM XML or FreeCAD (.FCStd) file",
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
            parent, "Open CAD File", "", UNIFIED_FILTER
        )
        if not path or not os.path.isfile(path):
            return None
        ext = Path(path).suffix.lower()
        try:
            if ext in (".step", ".stp"):
                return step_import.open(path)
            if ext in exchange_read.EXTENSIONS:
                return nx_prt_import.open(path)
            return App.openDocument(path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Open CAD File", str(exc))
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


class SaveBackCADCommand:
    def GetResources(self):
        return {
            "MenuText": "Save Back to NX, JT or Parasolid",
            "ToolTip": "Write everything shown to the Parasolid, JT or PLM XML file it was opened from, or to another one. "
                       "An NX part (.prt) gets a Parasolid file beside it, which NX opens",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import exchange_write, step_import
        from .commands import show_information

        doc, parent, title = App.ActiveDocument, Gui.getMainWindow(), "Save Back"
        default, why = exchange_write.default_path(doc)
        kinds = [f"{name} ({' '.join('*' + e for e in group)})" for name, group in exchange_write.FILTERS]
        first = next((k for k in kinds if f"*{Path(default).suffix}" in k), kinds[0])
        path, chosen = QtWidgets.QFileDialog.getSaveFileName(parent, title, default, ";;".join(kinds), first)
        if not path:
            return None
        if not Path(path).suffix:
            path += next((group[0] for k, (_n, group) in zip(kinds, exchange_write.FILTERS) if k == chosen), ".x_t")
        meta = step_import.get_exchange_meta(doc) or {}
        source = meta.get("source_path", "")
        if why and source and os.path.normcase(os.path.abspath(path)) == os.path.normcase(source):
            answer = QtWidgets.QMessageBox.question(
                parent, title, "Replace the file that was opened?\n\n" + "\n".join(why),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
            if answer != QtWidgets.QMessageBox.Yes:
                return None
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            report = exchange_write.save_back(doc, path)
        except Exception as exc:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(parent, title, str(exc))
            return None
        QtWidgets.QApplication.restoreOverrideCursor()
        show_information(report.text())
        return report.path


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
        from . import body_dialog, feature_rec_occt, modeless
        from .commands import show_information

        doc = App.ActiveDocument
        chosen = body_dialog.picked() or body_dialog.bodies(doc)
        if len(chosen) != 1:
            show_information("Recognize Features: " + (
                "select the body to recognize; this part shows several." if chosen else "there is no solid body in this part."))
            return None
        target = chosen[0]
        plan = feature_rec_occt.analyze_shape(target.obj.Shape)
        old = modeless.current("NXFeatureRecognitionDialog")
        if old is not None:
            old.close()
        return modeless.show("NXFeatureRecognitionDialog", lambda parent: FeatureRecognitionDialog(
            target.label, plan, parent=parent,
            on_rebuild=lambda: feature_rec_occt.rebuild_parametric_body(doc, target.obj, plan)), doc.Name)

COMMANDS = {
    "NXStyle_OpenCADFile": OpenCADFileCommand(),
    "NXStyle_SaveBackCAD": SaveBackCADCommand(),
    "NXStyle_SaveBackSTEP": SaveBackSTEPCommand(),
    "NXStyle_RecognizeFeatures": RecognizeFeaturesCommand(),
}
