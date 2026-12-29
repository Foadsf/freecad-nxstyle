# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology Optimization dialog (NX Block UI shape) and command.

Workflow, as in NX's topology optimization: pick the design domain (a plate
solid), pick what is locked and what is loaded (faces/edges -- bore faces give
rim-spread pin loads with protected collars), set the retained volume
fraction, filter radius, penalization and iteration budget, then run. The
dialog stays open beside the model: the highlighted step takes the next click
in the graphics window. The solver runs in the background with progress and
Cancel, while the density or stress field shows in the dialog and on the plate
itself (drawn over it; nothing is added to the document) and the compliance
trend plots as it falls. OK creates the extracted prismatic result body as one
undo step, with its parameters stored on it, so Edit Parameters reopens this
dialog exactly; Export STEP writes the result only after the reopen-and-verify
gate in topopt_fc passes.

Original layout and wording; no Siemens assets. What is not offered is stated
in the dialog, not hidden behind dead controls.

The solver needs NumPy and SciPy: both are imported when the dialog opens, not
with the workbench.
"""

from __future__ import annotations

import json
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, block_ui, modeless
from .qt import Qt, QtCore, QtGui, QtWidgets

KEY = "NXTopologyOptimizationDialog"
LOCKED, LOADED = (0.10, 0.35, 0.85), (0.85, 0.15, 0.10)        # the picks, outlined in the model
VOID, SOLID = (0.92, 0.93, 0.94), (0.04, 0.35, 0.39)
VOID_DARK, SOLID_DARK = (0.15, 0.17, 0.20), (0.25, 0.70, 0.75)
# blue -> cyan -> green -> yellow -> red heat stops (stress view)
_HEAT = [(0.0, (0.15, 0.27, 0.63)), (0.25, (0.0, 0.63, 0.78)), (0.5, (0.16, 0.71, 0.35)),
         (0.75, (0.94, 0.78, 0.16)), (1.0, (0.82, 0.16, 0.12))]


def field_colours(physical, von_mises, mode, scale, dark=False):
    """(rows, columns, 3) colours from 0 to 1 for a density or stress field."""
    import numpy as np
    from . import view_overlay
    void, solid = (np.array(c) for c in ((VOID_DARK, SOLID_DARK) if dark else (VOID, SOLID)))
    if mode == "stress" and von_mises is not None:
        heat = view_overlay.ramp(np.sqrt(np.clip(von_mises / max(scale or 0.0, 1e-30), 0, 1)), _HEAT)
        return np.where((physical > 0.1)[..., None], heat, void)
    part = np.clip(physical, 0, 1)[..., None]
    return void * (1 - part) + solid * part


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

    def text(self):
        if self.mode == "stress" and self.stress_scale:
            return f"{self.caption}  (red: {self.stress_scale:,.3g} MPa and more)"
        return self.caption

    def clear(self, caption):
        self.physical = self.von_mises = self.stress_scale = None
        self.caption = caption
        self.update()

    def _image(self):
        import numpy as np
        phys = self.physical
        nely, nelx = phys.shape
        dark = self.palette().color(QtGui.QPalette.Base).lightness() < 128
        rgb = (255 * field_colours(phys, self.von_mises, self.mode, self.stress_scale, dark)).astype(np.uint8)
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
        painter.drawText(8, self.height() - 8, self.text())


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

    STEPS = ("domain", "fixed", "loads")

    def __init__(self, document, target=None, existing=None, parent=None):
        super().__init__(parent)
        from . import topopt_core, topopt_fc
        self.core, self.fc = topopt_core, topopt_fc
        self.setObjectName(KEY)
        self.setWindowTitle("Topology Optimization")
        self.resize(1020, 680)
        self.document = document
        self.existing = None               # name of the result body that OK updates
        self.domain = None                 # (top object, path below it), as body_dialog.Target has it
        self.fixed_selections = []         # [(top object, path + element)]
        self.load_selections = []
        self.step = "domain"
        self.ran = None                    # the parameters behind the result
        self.result = None
        self.result_shape = None
        self.extract_report = None
        self.frame = None
        self.bores = []
        self.info = None
        self.history = []
        self.overlay = None
        self._mesh = None
        self._task = None
        self._latest = None                # the newest field from the solver's thread
        self._next = 0.0
        self._was = {}                     # visibility to give back when nothing is kept
        self._shape = None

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
        example = QtWidgets.QPushButton("Create Example Plate (3 bores)", domain_sec)
        example.setObjectName("topoptExample")
        example.setAutoDefault(False)
        example.setToolTip("A 120 x 80 x 8 mm plate with two support bores and one "
                           "loaded bore, wired up and ready to run")
        example.clicked.connect(self._example)
        domain_sec.add_widget(example)

        bc_sec = self.block.add_section("Loads and Constraints")
        self.fixed_block = block_ui.SelectionBlock(
            "topoptFixed", "Select Locked Faces / Edges", bc_sec, minimum=1)
        bc_sec.add_widget(self.fixed_block)
        self.fixity = QtWidgets.QComboBox(bc_sec)
        self.fixity.setObjectName("topoptFixity")
        for value in ("XY", "X", "Y"):
            self.fixity.addItem(value, value)
        bc_sec.add_row("Lock", self.fixity)
        self.load_block = block_ui.SelectionBlock(
            "topoptLoads", "Select Loaded Faces / Edges", bc_sec, minimum=1)
        bc_sec.add_widget(self.load_block)
        self.force_u = self._spin("topoptForceU", -1e6, 1e6, 0.0, " N")
        self.force_v = self._spin("topoptForceV", -1e6, 1e6, -4000.0, " N")
        self.force_labels = QtWidgets.QLabel(bc_sec), QtWidgets.QLabel(bc_sec)
        bc_sec.add_row(self.force_labels[0], self.force_u)
        bc_sec.add_row(self.force_labels[1], self.force_v)
        self._name_axes("X", "Y")
        hint = QtWidgets.QLabel(
            "Bore faces spread the load over the rim and keep a protected collar "
            "of solid material; edge/face picks lock or load the nearest grid nodes. "
            "Delete takes the marked ones out of a list.",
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
        for name in self.core.MATERIALS:
            if not name.startswith("Unit"):
                self.material.addItem(name, name)
        opt_sec.add_row("Material", self.material)
        self.collar = self._spin("topoptCollar", 0.0, 30.0, 5.0, " mm", decimals=1)
        self.collar.setToolTip("Protected solid wall kept around every through-bore")
        opt_sec.add_row("Bore collar wall", self.collar)

        run_sec = self.block.add_section("Run and Result")
        self.run_button = QtWidgets.QPushButton("Run Optimization", run_sec)
        self.run_button.setObjectName("topoptRun")
        self.run_button.setAutoDefault(False)
        self.run_button.clicked.connect(self.run)
        run_sec.add_widget(self.run_button)
        self.export_button = QtWidgets.QPushButton("Export STEP (verified)…", run_sec)
        self.export_button.setObjectName("topoptExportStep")
        self.export_button.setAutoDefault(False)
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_step_dialog)
        run_sec.add_widget(self.export_button)
        self.block.finish(note="Not offered: " + "; ".join(self.core.NOT_OFFERED) + ".")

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
        self.report = QtWidgets.QTextBrowser(self)
        self.report.setObjectName("topoptReport")
        self.report.setMaximumHeight(150)
        right.addWidget(self.report)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Apply |
            QtWidgets.QDialogButtonBox.Cancel, self)
        self.buttons.setObjectName("topoptButtons")
        self.buttons.accepted.connect(self.accept_result)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(lambda: self.accept_result(keep_open=True))
        for b in self.buttons.buttons():
            b.setAutoDefault(False)
        right.addWidget(self.block.status)                  # beside the picture, not below the scrolled form
        right.addWidget(self.buttons)
        outer.addLayout(right, 1)
        for step, block in zip(self.STEPS, (self.domain_block, self.fixed_block, self.load_block)):
            block.activated.connect(lambda _b, s=step: self.activate(s))
            block.removed.connect(lambda rows, s=step: self.remove(s, rows))
        for w in (self.force_u, self.force_v, self.volfrac, self.filter_mm, self.penal, self.iterations, self.cells,
                  self.collar):
            w.valueChanged.connect(self._outdate)
        for w in (self.fixity, self.material):
            w.currentIndexChanged.connect(self._outdate)
        self.continuation.toggled.connect(self._outdate)
        self._look = QtCore.QTimer(self)
        self._look.setSingleShot(True)
        self._look.setInterval(0)
        self._look.timeout.connect(self._selected)
        self._live = QtCore.QTimer(self)
        self._live.setInterval(60)
        self._live.timeout.connect(self._show_latest)
        self.finished.connect(lambda _r: self._leave())
        self._watch()
        if existing is not None:
            self.edit(existing)
        elif target is not None:
            self.set_domain(target)
        else:
            self._refresh()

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

    def _name_axes(self, u, v):
        """The directions the plate lies along: its longer side first."""
        for label, axis in zip(self.force_labels, (u, v)):
            label.setText(f"Force along {axis}")
        for i, words in enumerate((f"Lock {u} and {v}", f"Lock {u} only (roller)", f"Lock {v} only (roller)")):
            self.fixity.setItemText(i, words)

    @property
    def doc(self):
        return App.listDocuments().get(self.document)

    def plate(self):
        """The design domain as it is now, or None."""
        doc = self.doc
        if doc is None or not self.domain:
            return None
        try:
            return self.fc.plate(doc, self.domain)
        except self.core.TopoptError:
            return None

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
        p = dict(self.fc.DEFAULT_PARAMS)
        p.update(stored.get("params") or {})
        domain = stored.get("domain") or None
        self.domain = (domain, "") if isinstance(domain, str) else tuple(domain) if domain else None
        self.fixed_selections = [tuple(s) for s in stored.get("fixed") or []]
        self.load_selections = [tuple(s) for s in stored.get("loads") or []]
        for spin, key in ((self.volfrac, "volfrac"), (self.filter_mm, "filter_mm"), (self.penal, "penal"),
                          (self.iterations, "iterations"), (self.cells, "cells"), (self.force_u, "force_u"),
                          (self.force_v, "force_v"), (self.collar, "collar_wall_mm")):
            spin.setValue(p[key])
        self.continuation.setChecked(bool(p.get("continuation")))
        for combo, key in ((self.material, "material"), (self.fixity, "fixity")):
            i = combo.findData(p[key])
            if i >= 0:
                combo.setCurrentIndex(i)
        self.step = None

    def edit(self, existing):
        """Take up a result body again: OK then updates it."""
        self._give_back()
        self._forget()
        self.existing = existing.Name
        self._restore(editable(existing) or {})
        plate = self.plate()
        if plate is None:
            self.domain, self.step = None, "domain"
            self._refresh("The plate this result was made from is gone: select another.")
            return
        self._take_shape(plate)
        self._show_plate()
        self._refresh("The settings of this result are back; Run Optimization computes it again.")

    # ------------------------------------------------------------- the picks
    def activate(self, step):
        self.step = step
        self._show_plate()
        self._refresh()
        self._look.start()                                  # what is selected already counts

    def set_domain(self, target):
        """Take a plate; what cannot be one is refused at once, with the reason."""
        try:
            frame = self.fc.PlateFrame(target.shape)
            self.fc.section(target.shape, frame)
        except self.core.TopoptError as exc:
            self._refresh(f"{target.label}: {exc}", "error")
            return False
        self._forget()
        if self.domain != (target.root, target.path):
            self.fixed_selections, self.load_selections = [], []
        self.domain = (target.root, target.path)
        self._take_shape(target)
        self.step = "fixed"
        self._refresh()
        return True

    def _take_shape(self, target):
        self._shape = target.shape
        try:
            frame = self.fc.PlateFrame(target.shape)
        except self.core.TopoptError:
            return
        self._name_axes("XYZ"[frame.u_axis], "XYZ"[frame.v_axis])

    def _selected(self):
        """Something was selected in the model or the tree: it goes to the step that is lit."""
        from . import body_dialog
        if self._task is not None or self.step is None:
            return
        plate, taken, problem = self.plate(), False, ""
        mine = {"fixed": self.fixed_selections, "loads": self.load_selections}
        for s in Gui.Selection.getSelectionEx("", 0):
            if s.DocumentName != self.document:
                continue
            for sub in s.SubElementNames or ("",):
                target = body_dialog.at(s.Object, sub)
                if self.step == "domain" or plate is None:
                    if target is None or not target.shape.Solids:
                        problem = "That is no solid."
                        continue
                    Gui.Selection.clearSelection()          # its highlight would hide the colours
                    self.set_domain(target)
                    return
                element = sub.split(".")[-1]
                pick = (plate.root, plate.path + element)
                if target is None or target.key() != plate.key():
                    problem = f"That is not on {plate.label}: pick faces or edges of the plate."
                    continue
                other = mine["loads" if self.step == "fixed" else "fixed"]
                if pick in other:
                    problem = f"{element} is {'loaded' if self.step == 'fixed' else 'locked'} already."
                    continue
                try:
                    self.fc._resolve(plate, self.fc.PlateFrame(plate.shape), [pick])
                except self.core.TopoptError as exc:
                    problem = str(exc)
                    continue
                if pick not in mine[self.step]:
                    mine[self.step].append(pick)
                taken = True
        if taken:
            Gui.Selection.clearSelection()
            self._forget()
        if taken or problem:
            self._refresh(problem, "error" if problem else None)

    def remove(self, step, rows):
        if step == "domain":
            self.domain = None
            self.fixed_selections, self.load_selections = [], []
        else:
            items = self.fixed_selections if step == "fixed" else self.load_selections
            items[:] = [item for i, item in enumerate(items) if i not in rows]
        self.step = step
        self._forget()
        self._refresh()

    def _refresh_collectors(self):
        self.domain_block.set_items([self._label()] if self.domain else [])
        self.fixed_block.set_items([s.split(".")[-1] for _n, s in self.fixed_selections])
        self.load_block.set_items([s.split(".")[-1] for _n, s in self.load_selections])
        for step, block in zip(self.STEPS, (self.domain_block, self.fixed_block, self.load_block)):
            block.set_active(step == self.step)

    def _label(self):
        plate = self.plate()
        return plate.label if plate is not None else self.domain[0]

    def _mark_picks(self):
        """The locked faces and edges outlined in blue, the loaded ones in red."""
        overlay, plate = self._drawing(), self.plate()
        if overlay is None:
            return
        overlay.clear("mark")
        if plate is None:
            return
        from .view_overlay import _points
        for picks, colour in ((self.fixed_selections, LOCKED), (self.load_selections, LOADED)):
            shapes = [plate.element(sub) for _n, sub in picks]
            curves = [_points(e) for s in shapes if s is not None for e in (s.Edges or [s])]
            overlay.lines(curves, colour, 4, "mark", in_front=True, keep=True)

    # ------------------------------------------------------------- what is shown
    def _refresh(self, message=None, kind=None):
        """The lists, the outlines in the model, the buttons and the line that says what comes next."""
        self._refresh_collectors()
        self._mark_picks()
        ready = bool(self.domain and self.fixed_selections and self.load_selections)
        if self._task is not None:
            state = "warning", "Running: the settings wait until it is done or cancelled."
        elif not self.domain:
            state = "error", "Select the design-domain plate solid."
        elif not self.fixed_selections:
            state = "error", "Select the faces/edges to lock."
        elif not self.load_selections:
            state = "error", "Press Select Loaded Faces / Edges, then select them."
        elif self.result_shape is None:
            state = "warning", "Ready: Run Optimization."
        else:
            state = "ok", "Result ready: OK creates the body, Export STEP verifies on reopen."
        self.block.set_status(kind or state[0], message or state[1])
        idle = self._task is None
        self.block.setEnabled(idle)
        self.run_button.setEnabled(ready and idle)
        for which in (QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Apply):
            self.buttons.button(which).setEnabled(self.result_shape is not None and idle)
        self.export_button.setEnabled(self.result_shape is not None and idle)

    def _forget(self):
        """The result no longer belongs to what the dialog says."""
        had = self.result is not None
        self.result = self.result_shape = self.extract_report = self.ran = self._latest = self._mesh = None
        self.history = []
        if had:
            self.canvas.clear("Changed since the last run: run it again")
            self.trend.set_values([])
            self.report.clear()
        if self.overlay is not None:
            self.overlay.clear("faces")

    def _outdate(self, *_):
        """A setting changed: OK must not store it with a result made from others."""
        if self._task is None and self.result is not None:
            self._forget()
            self._refresh("The settings changed: Run Optimization again.")

    def _drawing(self):
        """The overlay in the graphics window, or None without one."""
        if self.overlay is None or self.overlay.root is None:
            try:
                from . import view_overlay
                self.overlay = view_overlay.Overlay(self.document)
            except Exception:
                self.overlay = None
        return self.overlay

    def _set_shown(self, obj, on):
        view = getattr(obj, "ViewObject", None)
        if view is not None and view.Visibility != on:
            self._was.setdefault(obj.Name, view.Visibility)
            view.Visibility = on

    def _show_plate(self):
        """The plate in place of the result made from it: something to pick on and to see the field on."""
        doc, plate = self.doc, self.plate()
        if doc is None or plate is None:
            return
        old = doc.getObject(self.existing) if self.existing else None
        if old is not None:
            self._set_shown(old, False)
        self._set_shown(plate.obj, True)

    def _give_back(self):
        doc = self.doc
        for name, on in self._was.items():
            obj = doc.getObject(name) if doc is not None else None
            if obj is not None:
                obj.ViewObject.Visibility = on
        self._was = {}

    def _example(self):
        doc = self.doc
        if doc is None:
            return
        doc.openTransaction("Example Plate")
        plate = self.fc.make_example_plate(doc)
        doc.commitTransaction()
        from . import body_dialog
        self.existing = None
        self._give_back()
        self.set_domain(body_dialog.at(plate))
        names = self.fc.bore_face_names(plate, self.fc.PlateFrame(plate.Shape))
        self.fixed_selections = [(plate.Name, n) for n in names[:2]]
        self.load_selections = [(plate.Name, names[2])]
        self.step = None
        try:
            Gui.SendMsgToActiveView("ViewFit")
        except Exception:
            pass
        self._refresh("Example plate ready: two locked bores, one loaded bore. Run it.")

    def _view_changed(self, _checked):
        self.canvas.mode = "density" if self.view_density.isChecked() else "stress"
        self.canvas.update()
        self._paint_plate()

    # ------------------------------------------------------------------ run
    def run(self):
        if self.doc is None or self._task is not None:
            return None
        params = self.params()
        self._forget()
        try:
            problem, frame, bores, info = self.fc.build_problem(
                self.doc, self.domain, self.fixed_selections, self.load_selections, params)
        except self.core.TopoptError as exc:
            self._refresh(str(exc), "error")
            return None
        self.frame, self.bores, self.info = frame, bores, info
        self.canvas.clear("Starting")
        self._show_plate()
        core, history, partial = self.core, self.history, []

        def work(cancelled, progress):
            def callback(now):
                history.append(now["compliance"])
                text = (f"Iteration {now['iteration']}: compliance {now['compliance']:,.4g} N*mm, "
                        f"volume {now['volfrac']:.3f}")
                progress(now["iteration"] / max(1, params["iterations"]), text)
                self._latest = now["physical"], now["von_mises"], text
            result = core.solve(problem, callback=callback, cancelled=cancelled)
            partial.append((result, core.extract_contours(result.physical)))
            return partial[0]

        def done(outcome):
            self._finished(params, *outcome)

        def stopped():
            if partial:                                     # what it had when it was stopped can still be kept
                self._finished(params, *partial[0])
            else:
                failed("Stopped.")

        def failed(message):
            self._task = None
            if self._closed():                              # and Qt has deleted its widgets
                return
            self._live.stop()
            self._forget()
            self.canvas.clear("Run the optimization to preview the design")
            self._refresh(message, "error")

        self._task = background.Task("Topology Optimization", work, done, failed, stopped,
                                     quiet=(self.core.TopoptError,))
        self._refresh()
        self._live.start()
        return self._task.start()

    def _closed(self):
        return self._picks is None

    def _finished(self, params, result, contours):
        self._task = None
        if self._closed():                                  # and Qt has deleted its widgets
            return
        self._live.stop()
        self._latest = None
        try:
            shape, report = self.fc.extract_solid(result, self.frame, self.bores, self.info, contours)
        except self.core.TopoptError as exc:
            self._show_field(result.physical, result.von_mises, "No body can be made of this")
            self._refresh(str(exc), "error")
            return
        self.result, self.ran = result, params
        self.result_shape, self.extract_report = shape, report
        self.canvas.stress_scale = None
        self._show_field(result.physical, result.von_mises,
                         f"Final: compliance {result.compliance:,.4g} N*mm, "
                         f"volume {result.volfrac:.3f}, {result.iterations} iterations")
        self.trend.set_values([h["compliance"] for h in result.history])
        self.report.setMarkdown(self.fc.result_report(params, self.info, result, report))
        if result.cancelled:
            self._refresh(f"Stopped after {result.iterations} iterations; OK keeps the design as it was then.", "warning")
        else:
            self._refresh()

    def _show_latest(self):
        """The newest field, as often as drawing it leaves time for everything else."""
        latest, now = self._latest, time.monotonic()
        if latest is None or now < self._next:
            return
        self._latest = None
        self._show_field(*latest)
        self.trend.set_values(self.history)
        self._next = time.monotonic() + max(0.2, 3 * (time.monotonic() - now))

    def _show_field(self, physical, von_mises, caption):
        self.canvas.set_field(physical, von_mises, caption)
        self._paint_plate()

    def _paint_plate(self):
        """The field on both flat sides of the plate in the model."""
        if self.canvas.physical is None or self.frame is None:
            return
        overlay = self._drawing()
        if overlay is None:
            return
        import numpy as np
        if self._mesh is None:
            self._mesh = self.fc.preview_mesh(self.frame, self.info)
        inside = (self.info["domain"]).ravel()
        colours = field_colours(self.canvas.physical, self.canvas.von_mises, self.canvas.mode, self.canvas.stress_scale)
        points, triangles = self._mesh
        overlay.faces(points, triangles.reshape(-1, 4, 3)[inside].reshape(-1, 3),
                      np.repeat(colours.reshape(-1, 3)[inside], 4, axis=0), each="triangle")

    # -------------------------------------------------------------- outcomes
    def accept_result(self, keep_open=False):
        doc = self.doc
        if self.result_shape is None or doc is None:
            self._refresh()
            return None
        old, plate = doc.getObject(self.existing) if self.existing else None, self.plate()
        doc.openTransaction("Edit Topology Optimization" if old is not None else "Topology Optimization")
        try:
            obj = self.fc.store_result(
                doc, self.result_shape, self.ran, self.domain, self.fixed_selections,
                self.load_selections, self.result, self.extract_report, existing=old)
            obj.Visibility = True
            if plate is not None:
                plate.obj.Visibility = False                # it fills the same space
        except Exception:
            doc.abortTransaction()
            raise
        doc.commitTransaction()
        self.existing, self._was = obj.Name, {}
        if self.overlay is not None:
            self.overlay.clear()
        if keep_open:
            self.step = None
            self._refresh("The body is made; change a setting and run again to update it, or close.")
        else:
            self.accept()
        return obj

    def export_step(self, path):
        """Verified STEP export of the current result; returns the check report."""
        if self.result_shape is None:
            raise self.core.TopoptError("run the optimization before exporting STEP")
        report = self.fc.verify_step(
            self.result_shape, path, self.frame, self.bores,
            self.extract_report["density_volume_mm3"])
        self.report.setMarkdown(self.fc.result_report(self.ran, self.info, self.result, self.extract_report, report))
        self._refresh(f"STEP verified on reopen: {path}")
        return report

    def _export_step_dialog(self):
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Topology Optimization STEP", "topology-optimization.step",
            "STEP (*.step *.stp)")
        if not path:
            return
        try:
            self.export_step(path)
        except (self.core.TopoptError, OSError) as exc:
            self._refresh(str(exc), "error")

    # -------------------------------------------------------------- following the document
    def _watch(self):
        dialog = self

        class Picks:
            def addSelection(self, *_):
                dialog._look.start()

            def setSelection(self, *_):
                dialog._look.start()

        class Changes:
            def slotRecomputedDocument(self, doc):
                if doc.Name == dialog.document:
                    dialog._changed()

            slotUndoDocument = slotRedoDocument = slotRecomputedDocument

        self._picks, self._changes = Picks(), Changes()
        try:
            Gui.Selection.addObserver(self._picks, 0)
            App.addDocumentObserver(self._changes)
        except Exception:
            pass                                            # without a FreeCAD window

    def _changed(self):
        """The plate changed or went: a result of the old one must not be stored."""
        if not self.domain:
            return
        plate = self.plate()
        if plate is not None and self._shape is not None and _same(plate.shape, self._shape):
            return
        if self._task is not None:
            self._task.stop()
        self._forget()
        if plate is None:
            self.remove("domain", set())
            return
        self._take_shape(plate)
        self._refresh("The plate has changed: check the picks, then run again.", "warning")

    def _leave(self):
        """Closed in whatever way: nothing of the preview stays."""
        if self._closed():
            return
        try:
            Gui.Selection.removeObserver(self._picks)
            App.removeDocumentObserver(self._changes)
        except Exception:
            pass
        self._picks = None
        self._look.stop()
        self._live.stop()
        if self._task is not None:
            self._task.stop()
        self._give_back()
        if self.overlay is not None:
            self.overlay.close()
            self.overlay = None


def _same(a, b):
    """The same solid in the same place; inside a part or an assembly every reading of it is a new copy."""
    def key(s):
        box = s.BoundBox
        return (len(s.Faces), len(s.Edges), *(round(x, 6) for x in (
            s.Volume, s.Area, *s.CenterOfGravity, box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)))
    return a.isSame(b) or key(a) == key(b)


def editable(obj):
    """The stored dialog state if ``obj`` is a topology-optimization result."""
    if "TopoptParameters" not in getattr(obj, "PropertiesList", []):
        return None
    try:
        return json.loads(obj.TopoptParameters)
    except (ValueError, TypeError):
        return None


def start(existing=None):
    """Open the dialog on the selected plate, on the only body there is, or asking for one."""
    from . import body_dialog
    doc = existing.Document if existing is not None else App.ActiveDocument
    target = None
    if existing is None:
        chosen = [t for t in body_dialog.picked() if editable(t.obj) is None]
        if not chosen:
            only = body_dialog.bodies(doc)
            chosen = only if len(only) == 1 and editable(only[0].obj) is None else []
        target = chosen[-1] if chosen else None
    Gui.Selection.clearSelection()
    old = modeless.current(KEY)
    if old is not None and getattr(old, "nx_document", None) == doc.Name and old._task is None:
        if existing is not None:
            old.edit(existing)
        elif target is not None:
            old.set_domain(target)
    return modeless.show(
        KEY, lambda parent: TopologyOptimizationDialog(doc.Name, target, existing, parent), doc.Name)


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
