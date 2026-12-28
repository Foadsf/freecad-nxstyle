# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology Optimization dialog (NX Block UI shape) and command.

Workflow, as in NX's topology optimization: pick the design domain (a plate
solid), pick what is locked and what is loaded (faces/edges -- bore faces give
rim-spread pin loads with protected collars), set the retained volume
fraction, filter radius, penalization and iteration budget, then run. The
density and stress fields preview live in the dialog and as a thresholded 3D
overlay while the solver runs in the background with progress and Cancel; the
compliance trend plots as it falls. OK creates the extracted prismatic result
body with its parameters stored on it, so Edit Parameters reopens this dialog
exactly; Export STEP writes the result only after the reopen-and-verify gate
in topopt_fc passes.

Original layout and wording; no Siemens assets. What is not offered is stated
in the dialog, not hidden behind dead controls.
"""

from __future__ import annotations

import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, block_ui, topopt_core as core, topopt_fc
from .qt import Qt, QtCore, QtGui, QtWidgets

_open_dialogs = []

# blue -> cyan -> green -> yellow -> red heat stops (stress view)
_HEAT = [(0.0, (38, 70, 160)), (0.25, (0, 160, 200)), (0.5, (40, 180, 90)),
         (0.75, (240, 200, 40)), (1.0, (210, 40, 30))]


def _heat_rgb(t):
    t = max(0.0, min(1.0, float(t)))
    for (t0, c0), (t1, c1) in zip(_HEAT, _HEAT[1:]):
        if t <= t1:
            f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return tuple(int(c0[i] + f * (c1[i] - c0[i])) for i in range(3))
    return _HEAT[-1][1]


class FieldCanvas(QtWidgets.QWidget):
    """Live density / stress field preview, painted from the solver's arrays."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topoptCanvas")
        self.setMinimumSize(380, 260)
        self.mode = "density"          # or "stress"
        self.physical = None
        self.von_mises = None
        self.stress_scale = None       # fixed for the run once set (MPa)
        self.caption = "Run the optimization to preview the design"

    def set_field(self, physical, von_mises, caption=""):
        self.physical = physical
        self.von_mises = von_mises
        if caption:
            self.caption = caption
        if self.stress_scale is None and von_mises is not None and von_mises.size:
            peak = float(von_mises.max())
            if peak > 0:
                self.stress_scale = 1.5 * peak
        self.update()

    def reset_scale(self):
        self.stress_scale = None

    def _image(self):
        import numpy as np
        phys = self.physical
        nely, nelx = phys.shape
        rgb = np.zeros((nely, nelx, 3), dtype=np.uint8)
        dark = self.palette().color(QtGui.QPalette.Base).lightness() < 128
        void = (38, 44, 50) if dark else (235, 238, 240)
        if self.mode == "stress" and self.von_mises is not None:
            scale = self.stress_scale or max(float(self.von_mises.max()), 1e-30)
            t = np.sqrt(np.clip(self.von_mises / scale, 0, 1))
            for i in range(nely):
                for j in range(nelx):
                    if phys[i, j] <= 0.02:
                        rgb[i, j] = void
                    else:
                        rgb[i, j] = _heat_rgb(t[i, j])
        else:
            # material in deep teal on near-white; grey densities shade between
            base = np.array(void, dtype=float)
            solid = np.array([64, 178, 190] if dark else [11, 90, 100], dtype=float)
            frac = np.clip(phys, 0, 1)[..., None]
            rgb[:] = (base * (1 - frac) + solid * frac).astype(np.uint8)
        rgb = np.ascontiguousarray(rgb[::-1])          # row 0 is the bottom
        image = QtGui.QImage(rgb.data, nelx, nely, 3 * nelx, QtGui.QImage.Format_RGB888)
        return image.copy()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QtGui.QPalette.Base))
        if self.physical is None:
            painter.setPen(self.palette().color(QtGui.QPalette.PlaceholderText)
                           if hasattr(QtGui.QPalette, "PlaceholderText")
                           else QtGui.QColor(120, 130, 140))
            painter.drawText(self.rect(), Qt.AlignCenter, self.caption)
            return
        image = self._image()
        area = self.rect().adjusted(8, 8, -8, -28)
        scaled = image.scaled(area.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        x = area.x() + (area.width() - scaled.width()) // 2
        y = area.y() + (area.height() - scaled.height()) // 2
        painter.drawImage(x, y, scaled)
        painter.setPen(self.palette().color(QtGui.QPalette.Text))
        painter.drawText(8, self.height() - 8, self.caption)


class TrendCanvas(QtWidgets.QWidget):
    """Compliance trend (log scale) as the iterations accumulate."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topoptTrend")
        self.setMinimumHeight(84)
        self.values = []

    def set_values(self, values):
        self.values = list(values)
        self.update()

    def paintEvent(self, _event):
        import math
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QtGui.QPalette.Base))
        painter.setPen(self.palette().color(QtGui.QPalette.Text))
        painter.drawText(8, 14, "Compliance trend (log)")
        if len(self.values) < 2:
            return
        logs = [math.log10(max(v, 1e-30)) for v in self.values]
        lo, hi = min(logs), max(logs)
        if hi - lo < 1e-9:
            hi = lo + 1.0
        area = self.rect().adjusted(8, 20, -8, -8)
        points = []
        for i, value in enumerate(logs):
            x = area.x() + area.width() * i / (len(logs) - 1)
            y = area.y() + area.height() * (1 - (value - lo) / (hi - lo))
            points.append(QtCore.QPointF(x, y))
        painter.setPen(QtGui.QPen(QtGui.QColor(11, 110, 121), 2))
        painter.drawPolyline(QtGui.QPolygonF(points))


class TopologyOptimizationDialog(QtWidgets.QDialog):
    """The Block UI dialog. Non-modal: the model stays pickable while it is open."""

    def __init__(self, doc=None, existing=None, parent=None):
        super().__init__(parent or Gui.getMainWindow())
        self.setObjectName("NXTopologyOptimizationDialog")
        self.setWindowTitle("Topology Optimization")
        self.resize(1020, 680)
        self.doc = doc or App.ActiveDocument
        self.existing = existing
        self.domain_name = None
        self.fixed_selections = []
        self.load_selections = []
        self.result = None
        self.result_shape = None
        self.extract_report = None
        self.frame = None
        self.bores = []
        self.info = None
        self.history = []
        self._preview_obj = None
        self._task = None

        outer = QtWidgets.QHBoxLayout(self)
        self.block = block_ui.BlockDialog("Topology Optimization", self)
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.block)
        scroll.setMinimumWidth(400)
        outer.addWidget(scroll, 0)

        domain_sec = self.block.add_section("Design Domain")
        self.domain_block = block_ui.SelectionBlock(
            "topoptDomain", "Select Plate Solid", domain_sec, minimum=1)
        domain_sec.add_widget(self.domain_block)
        domain_sec.add_widget(self._use_button("topoptUseDomain", self._use_domain))
        example = QtWidgets.QPushButton("Create Example Plate (3 bores)", domain_sec)
        example.setObjectName("topoptExample")
        example.setToolTip("A 120 x 80 x 8 mm plate with two support bores and one "
                           "loaded bore, wired up and ready to run")
        example.clicked.connect(self._example)
        domain_sec.add_widget(example)

        bc_sec = self.block.add_section("Loads and Constraints")
        self.fixed_block = block_ui.SelectionBlock(
            "topoptFixed", "Select Locked Faces / Edges", bc_sec, minimum=1)
        bc_sec.add_widget(self.fixed_block)
        bc_sec.add_widget(self._use_button("topoptUseFixed", self._use_fixed))
        self.fixity = QtWidgets.QComboBox(bc_sec)
        self.fixity.setObjectName("topoptFixity")
        for text, value in (("Lock X and Y", "XY"), ("Lock X only (roller)", "X"),
                            ("Lock Y only (roller)", "Y")):
            self.fixity.addItem(text, value)
        bc_sec.add_row("Lock", self.fixity)
        self.load_block = block_ui.SelectionBlock(
            "topoptLoads", "Select Loaded Faces / Edges", bc_sec, minimum=1)
        bc_sec.add_widget(self.load_block)
        bc_sec.add_widget(self._use_button("topoptUseLoads", self._use_loads))
        self.force_u = self._spin("topoptForceU", -1e6, 1e6, 0.0, " N")
        self.force_v = self._spin("topoptForceV", -1e6, 1e6, -4000.0, " N")
        bc_sec.add_row("Force X (plate u)", self.force_u)
        bc_sec.add_row("Force Y (plate v)", self.force_v)
        hint = QtWidgets.QLabel(
            "Bore faces spread the load over the rim and keep a protected collar "
            "of solid material; edge/face picks lock or load the nearest grid nodes.",
            bc_sec)
        hint.setWordWrap(True)
        bc_sec.add_widget(hint)

        opt_sec = self.block.add_section("Optimization")
        self.volfrac = self._spin("topoptVolfrac", 0.05, 0.95, 0.45, "", decimals=2, step=0.05)
        opt_sec.add_row("Retained volume fraction", self.volfrac)
        self.filter_mm = self._spin("topoptFilter", 0.5, 50.0, 5.0, " mm", decimals=1)
        self.filter_mm.setToolTip("Density-filter radius: larger means smoother, "
                                  "thicker members and no checkerboarding")
        opt_sec.add_row("Filter radius", self.filter_mm)
        self.penal = self._spin("topoptPenal", 1.0, 5.0, 3.0, "", decimals=1, step=0.5)
        opt_sec.add_row("Penalization (SIMP p)", self.penal)
        self.continuation = QtWidgets.QCheckBox("Continuation (ramp p from 1)", opt_sec)
        self.continuation.setObjectName("topoptContinuation")
        opt_sec.add_widget(self.continuation)
        self.iterations = QtWidgets.QSpinBox(opt_sec)
        self.iterations.setObjectName("topoptIterations")
        self.iterations.setRange(5, 500)
        self.iterations.setValue(120)
        opt_sec.add_row("Max iterations", self.iterations)
        self.cells = QtWidgets.QSpinBox(opt_sec)
        self.cells.setObjectName("topoptCells")
        self.cells.setRange(16, 160)
        self.cells.setValue(72)
        self.cells.setToolTip("Cells along the plate's longer axis; the grid is "
                              "capped at 40,000 cells")
        opt_sec.add_row("Resolution (cells, long axis)", self.cells)
        self.material = QtWidgets.QComboBox(opt_sec)
        self.material.setObjectName("topoptMaterial")
        for name in core.MATERIALS:
            if not name.startswith("Unit"):
                self.material.addItem(name, name)
        opt_sec.add_row("Material", self.material)
        self.collar = self._spin("topoptCollar", 0.0, 30.0, 5.0, " mm", decimals=1)
        self.collar.setToolTip("Protected solid wall kept around every through-bore")
        opt_sec.add_row("Bore collar wall", self.collar)

        run_sec = self.block.add_section("Run and Result")
        self.run_button = QtWidgets.QPushButton("Run Optimization", run_sec)
        self.run_button.setObjectName("topoptRun")
        self.run_button.clicked.connect(self.run)
        run_sec.add_widget(self.run_button)
        self.export_button = QtWidgets.QPushButton("Export STEP (verified)…", run_sec)
        self.export_button.setObjectName("topoptExportStep")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_step_dialog)
        run_sec.add_widget(self.export_button)
        self.block.finish(note="Not offered: " + "; ".join(core.NOT_OFFERED) + ".")

        right = QtWidgets.QVBoxLayout()
        view_row = QtWidgets.QHBoxLayout()
        self.view_density = QtWidgets.QRadioButton("Density", self)
        self.view_density.setObjectName("topoptViewDensity")
        self.view_density.setChecked(True)
        self.view_stress = QtWidgets.QRadioButton("Stress (von Mises)", self)
        self.view_stress.setObjectName("topoptViewStress")
        self.view_density.toggled.connect(self._view_changed)
        view_row.addWidget(self.view_density)
        view_row.addWidget(self.view_stress)
        view_row.addStretch(1)
        right.addLayout(view_row)
        self.canvas = FieldCanvas(self)
        right.addWidget(self.canvas, 1)
        self.trend = TrendCanvas(self)
        right.addWidget(self.trend)
        self.report = QtWidgets.QPlainTextEdit(self)
        self.report.setObjectName("topoptReport")
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(150)
        right.addWidget(self.report)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Apply |
            QtWidgets.QDialogButtonBox.Cancel, self)
        self.buttons.setObjectName("topoptButtons")
        self.buttons.accepted.connect(self.accept_result)
        self.buttons.rejected.connect(self.cancel)
        apply_button = self.buttons.button(QtWidgets.QDialogButtonBox.Apply)
        apply_button.clicked.connect(lambda: self.accept_result(keep_open=True))
        self.status_label = QtWidgets.QLabel(self)
        self.status_label.setObjectName("topoptStatus")
        self.status_label.setWordWrap(True)
        right.addWidget(self.status_label)
        right.addWidget(self.buttons)
        outer.addLayout(right, 1)
        self.block.attach_buttons(self.buttons)
        self._refresh_status()
        if existing is not None:
            stored = topopt_fc.stored_parameters(existing)
            if stored:
                self._restore(stored)

    # ------------------------------------------------------------- helpers
    def _spin(self, name, lo, hi, value, suffix, decimals=0, step=1.0):
        spin = QtWidgets.QDoubleSpinBox(self)
        spin.setObjectName(name)
        spin.setRange(lo, hi)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def _use_button(self, name, slot):
        button = QtWidgets.QPushButton("Use Current Selection", self)
        button.setObjectName(name)
        button.clicked.connect(slot)
        return button

    def params(self):
        return {
            "volfrac": float(self.volfrac.value()),
            "filter_mm": float(self.filter_mm.value()),
            "penal": float(self.penal.value()),
            "continuation": bool(self.continuation.isChecked()),
            "iterations": int(self.iterations.value()),
            "cells": int(self.cells.value()),
            "material": self.material.currentData(),
            "force_u": float(self.force_u.value()),
            "force_v": float(self.force_v.value()),
            "fixity": self.fixity.currentData(),
            "collar_wall_mm": float(self.collar.value()),
        }

    def _restore(self, stored):
        p = dict(topopt_fc.DEFAULT_PARAMS)
        p.update(stored.get("params") or {})
        self.domain_name = stored.get("domain")
        self.fixed_selections = [tuple(s) for s in stored.get("fixed") or []]
        self.load_selections = [tuple(s) for s in stored.get("loads") or []]
        self.volfrac.setValue(p["volfrac"])
        self.filter_mm.setValue(p["filter_mm"])
        self.penal.setValue(p["penal"])
        self.continuation.setChecked(bool(p.get("continuation")))
        self.iterations.setValue(int(p["iterations"]))
        self.cells.setValue(int(p["cells"]))
        self.force_u.setValue(p["force_u"])
        self.force_v.setValue(p["force_v"])
        self.collar.setValue(p["collar_wall_mm"])
        i = self.material.findData(p["material"])
        if i >= 0:
            self.material.setCurrentIndex(i)
        i = self.fixity.findData(p["fixity"])
        if i >= 0:
            self.fixity.setCurrentIndex(i)
        self._refresh_collectors()
        self._refresh_status("Parameters restored from the result body; Run to recompute.")

    def _refresh_collectors(self):
        self.domain_block.set_items([self.domain_name] if self.domain_name else [])
        self.fixed_block.set_items([f"{n}.{s}" if s else n
                                    for n, s in self.fixed_selections])
        self.load_block.set_items([f"{n}.{s}" if s else n
                                   for n, s in self.load_selections])

    def _status(self, kind, message):
        self.block.set_status(kind, message)
        label = getattr(self, "status_label", None)
        if label is not None:
            label.setText(message)
            label.setStyleSheet(block_ui.STYLE.get(kind, ""))

    def _refresh_status(self, message=None):
        if not self.domain_name:
            self._status("error", "Select the design-domain plate solid.")
        elif not self.fixed_selections:
            self._status("error", "Select faces/edges to lock.")
        elif not self.load_selections:
            self._status("error", "Select faces/edges to load.")
        elif self.result is None:
            self._status("warning", message or "Ready: Run Optimization.")
        else:
            self._status("ok", message or "Result ready: OK creates the body.")
        ready = bool(self.domain_name and self.fixed_selections and self.load_selections)
        self.run_button.setEnabled(ready)
        ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        apply_button = self.buttons.button(QtWidgets.QDialogButtonBox.Apply)
        for button in (ok, apply_button):
            if button is not None:
                button.setEnabled(self.result is not None)
        self.export_button.setEnabled(self.result_shape is not None)

    def _selection(self):
        """[(object name, subelement)] from the current FreeCAD selection."""
        picked = []
        for sel in Gui.Selection.getSelectionEx():
            subs = list(getattr(sel, "SubElementNames", []) or [])
            if subs:
                picked += [(sel.Object.Name, sub) for sub in subs]
            else:
                picked.append((sel.Object.Name, ""))
        return picked

    def _use_domain(self):
        picked = self._selection()
        solids = []
        for name, _sub in picked:
            obj = self.doc.getObject(name) if self.doc else None
            if obj is not None and getattr(obj, "Shape", None) is not None \
                    and obj.Shape.Solids:
                solids.append(name)
        if not solids:
            self._status("error", "Select a solid plate in the graphics window first.")
            return
        self.domain_name = solids[0]
        self.result = None
        self._refresh_collectors()
        self._refresh_status()

    def _use_fixed(self):
        picked = self._selection()
        if not picked:
            self._status("error", "Select support faces/edges first.")
            return
        self.fixed_selections = picked
        self.result = None
        self._refresh_collectors()
        self._refresh_status()

    def _use_loads(self):
        picked = self._selection()
        if not picked:
            self._status("error", "Select loaded faces/edges first.")
            return
        self.load_selections = picked
        self.result = None
        self._refresh_collectors()
        self._refresh_status()

    def _example(self):
        if self.doc is None:
            self.doc = App.newDocument("TopologyOptimization")
        plate = topopt_fc.make_example_plate(self.doc)
        frame = topopt_fc.PlateFrame(plate.Shape)
        names = topopt_fc.bore_face_names(plate, frame)
        self.domain_name = plate.Name
        if len(names) >= 3:
            self.fixed_selections = [(plate.Name, names[0]), (plate.Name, names[1])]
            self.load_selections = [(plate.Name, names[2])]
        self.result = None
        self._refresh_collectors()
        self._refresh_status("Example plate ready: two locked bores, one loaded bore. Run it.")

    def _view_changed(self, _checked):
        self.canvas.mode = "density" if self.view_density.isChecked() else "stress"
        self.canvas.update()

    # ------------------------------------------------------------------ run
    def run(self):
        if self.doc is None:
            self._status("error", "No document is open.")
            return None
        params = self.params()
        try:
            problem, frame, bores, info = topopt_fc.build_problem(
                self.doc, self.domain_name, self.fixed_selections,
                self.load_selections, params)
        except core.TopoptError as exc:
            self._status("error", str(exc))
            return None
        self.frame, self.bores, self.info = frame, bores, info
        self.history = []
        self.canvas.reset_scale()
        self.trend.set_values([])
        last_preview = [0.0]
        task_holder = []

        def work(cancelled, progress):
            def callback(info_iter):
                self.history.append(info_iter["compliance"])
                progress(info_iter["iteration"] / max(1, params["iterations"]),
                         f"Iteration {info_iter['iteration']}: compliance "
                         f"{info_iter['compliance']:,.4g} N*mm, volume "
                         f"{info_iter['volfrac']:.3f}")
                now = time.monotonic()
                if now - last_preview[0] >= 0.25:
                    last_preview[0] = now
                    physical = info_iter["physical"].copy()
                    von_mises = info_iter["von_mises"].copy()
                    caption = (f"Iteration {info_iter['iteration']}  "
                               f"compliance {info_iter['compliance']:,.4g} N*mm  "
                               f"volume {info_iter['volfrac']:.3f}")
                    task_holder[0].in_freecad(
                        lambda: self._show_preview(physical, von_mises, caption))
                return not cancelled()
            return core.solve(problem, callback=callback, cancelled=cancelled)

        def done(result):
            self.result = result
            try:
                shape, report = topopt_fc.extract_solid(result, frame, bores, info)
            except core.TopoptError as exc:
                self.result_shape = None
                self._status("error", str(exc))
                self.report.setPlainText(str(exc))
                return
            self.result_shape, self.extract_report = shape, report
            self._show_preview(result.physical, result.von_mises,
                               f"Final: compliance {result.compliance:,.4g} N*mm, "
                               f"volume {result.volfrac:.3f}, {result.iterations} iterations")
            self.trend.set_values([h["compliance"] for h in result.history])
            self.report.setPlainText(
                topopt_fc.result_report(params, info, result, report))
            self._refresh_status(
                "Result ready: OK creates the body, Export STEP verifies on reopen."
                if not result.cancelled else
                "Stopped early; the partial design is shown and can still be kept.")

        def failed(message):
            self._status("error", message)
            self.report.setPlainText(message)

        task = background.Task("Topology Optimization", work, done, failed,
                               quiet=(core.TopoptError,), modal=True)
        task_holder.append(task)
        self._task = task
        return task.start()

    def _show_preview(self, physical, von_mises, caption):
        self.canvas.set_field(physical, von_mises, caption)
        self.trend.set_values(self.history)
        if self.doc is None or self.frame is None:
            return
        shape = topopt_fc.preview_shape(physical, self.frame, self.info)
        if shape is None:
            return
        if self._preview_obj is None or self._preview_obj.Name not in \
                [o.Name for o in self.doc.Objects]:
            self._preview_obj = self.doc.addObject("Part::Feature", "TopoptPreview")
            self._preview_obj.Label = "Topology Optimization Preview"
        self._preview_obj.Shape = shape
        view = getattr(self._preview_obj, "ViewObject", None)
        if view is not None:
            view.ShapeColor = (0.04, 0.43, 0.47)
            view.Transparency = 25
        self.doc.recompute()

    def _remove_preview(self):
        if self._preview_obj is not None and self.doc is not None:
            try:
                self.doc.removeObject(self._preview_obj.Name)
                self.doc.recompute()
            except Exception:
                pass
            self._preview_obj = None

    # -------------------------------------------------------------- outcomes
    def accept_result(self, keep_open=False):
        if self.result is None or self.result_shape is None:
            self._refresh_status()
            return None
        obj = topopt_fc.store_result(
            self.doc, self.result_shape, self.params(), self.domain_name,
            self.fixed_selections, self.load_selections, self.result,
            self.extract_report, existing=self.existing)
        self.existing = obj
        self._remove_preview()
        if not keep_open:
            self.close()
        else:
            self._refresh_status("Result body updated; adjust and Run again, or Cancel to close.")
        return obj

    def cancel(self):
        self._remove_preview()
        self.close()

    def export_step(self, path):
        """Verified STEP export of the current result; returns the check report."""
        if self.result_shape is None:
            raise core.TopoptError("run the optimization before exporting STEP")
        report = topopt_fc.verify_step(
            self.result_shape, path, self.frame, self.bores,
            self.extract_report["density_volume_mm3"])
        self.report.setPlainText(topopt_fc.result_report(self.params(), self.info,
            self.result, self.extract_report, report))
        self._refresh_status(f"STEP verified on reopen: {path}")
        return report

    def _export_step_dialog(self):
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Topology Optimization STEP", "topology-optimization.step",
            "STEP (*.step *.stp)")
        if not path:
            return
        try:
            self.export_step(path)
        except core.TopoptError as exc:
            self._status("error", str(exc))
            self.report.setPlainText(str(exc))



def editable(obj):
    """The stored dialog state if ``obj`` is a topology-optimization result."""
    return topopt_fc.stored_parameters(obj)


def start(existing=None):
    doc = App.ActiveDocument
    if doc is None:
        doc = App.newDocument("TopologyOptimization")
    dialog = TopologyOptimizationDialog(doc, existing=existing)
    if existing is None:
        # prefill the domain from a selected solid, the common entry point
        for obj in Gui.Selection.getSelection():
            if getattr(obj, "Shape", None) is not None and obj.Shape.Solids \
                    and editable(obj) is None:
                dialog.domain_name = obj.Name
                dialog._refresh_collectors()
                dialog._refresh_status()
                break
    dialog.show()
    _open_dialogs[:] = [d for d in _open_dialogs if d.isVisible()] + [dialog]
    return dialog


class TopologyOptimizationCommand:
    def GetResources(self):
        return {
            "MenuText": "Topology Optimization",
            "ToolTip": "SIMP topology optimization of a plate: design domain, locked and "
                       "loaded faces/edges (bore rims keep protected collars), retained "
                       "volume fraction, live density/stress preview, extracted result "
                       "body and verified STEP export",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        selection = Gui.Selection.getSelection()
        if len(selection) == 1 and editable(selection[0]) is not None:
            return start(existing=selection[0])
        return start()


COMMANDS = {
    "NXStyle_TopologyOptimization": TopologyOptimizationCommand(),
}
