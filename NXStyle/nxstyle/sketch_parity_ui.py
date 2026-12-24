# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Sketcher parity presentation (tranche 5): Relations Browser, dimension
dialog, inference settings, Pattern Curve and Project Curve dialogs, Rapid
Dimension, dynamic-dimension Tab cycling, and double-click dimension editing.

Widgets are Qt-only (host work is injected as callbacks) so the offscreen Qt
tests drive them without FreeCAD; the command classes and guards at the bottom
wire them to a real sketch through sketch_parity_host. Dialogs float over the
graphics window (a task panel would end sketch edit on this host); MB2 in the
graphics window is OK, as in NX. Original layout, wording and icons only.
"""

import os
import sys
import time

from . import sketch_parity_core as core
from . import theme
from .block_ui import BlockDialog, LengthField
from .qt import Qt, QtCore, QtWidgets

ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "icons")


def _icon(name):
    return os.path.join(ICONS, name)


def _table_style():
    t = theme.TOKENS
    return (f"QTreeWidget, QTableWidget {{ background: {t['panel']}; color: {t['text']};"
            f" border: 1px solid {t['line']}; }}"
            f"QHeaderView::section {{ background: {t['panel-alt']}; color: {t['muted']};"
            f" border: none; border-bottom: 1px solid {t['line']}; padding: 3px 6px;"
            " font-weight: bold; }"
            f"QTreeWidget::item:selected {{ background: {t['tint2']}; color: {t['text']}; }}")


def _hint(text):
    label = QtWidgets.QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {theme.TOKENS['muted']};")
    return label


# ------------------------------------------------------------------ Relations Browser
class RelationsBrowserWidget(QtWidgets.QWidget):
    """NX's Relations Browser: grouped/filterable relations, DoF status,
    click-to-highlight, isolate-by-curve, delete and driving/reference toggle."""

    def __init__(self, rows=(), on_select=None, on_delete=None, on_toggle=None,
                 on_refresh=None, on_edit=None, parent=None, curve_provider=None):
        super().__init__(parent)
        self.setObjectName("NXRelationsBrowser")
        self.on_select, self.on_delete, self.on_toggle = on_select, on_delete, on_toggle
        self.on_refresh, self.on_edit = on_refresh, on_edit
        self._rows = list(rows)
        self.isolate_curve = None
        self.curve_provider = curve_provider   # f() -> the selected curve's GeoId, or None
        self._seen = None
        lay = QtWidgets.QVBoxLayout(self)
        self.dof_label = QtWidgets.QLabel("Sketch constraint status")
        self.dof_label.setObjectName("nxRelationsDoF")
        self.dof_label.setWordWrap(True)
        self.dof_label.setStyleSheet(f"font-weight: bold; color: {theme.TOKENS['accent']};")
        lay.addWidget(self.dof_label)
        row = QtWidgets.QHBoxLayout()
        self.filter = QtWidgets.QComboBox()
        self.filter.setObjectName("nxRelationsFilter")
        self.filter.setAccessibleName("Relation filter")
        for key, label in (("all", "All Relations"), ("driving", "Driving Dimensions"),
                           ("reference", "Reference Dimensions"),
                           ("problems", "Conflicting / Redundant"),
                           ("satisfied", "Satisfied"), ("dimensions", "Dimensions"),
                           ("geometric", "Geometric")):
            self.filter.addItem(label, key)
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh())
        row.addWidget(self.filter)
        self.type_filter = QtWidgets.QComboBox()
        self.type_filter.setObjectName("nxRelationsType")
        self.type_filter.setAccessibleName("Relation type")
        self.type_filter.currentIndexChanged.connect(lambda _i: self.refresh())
        row.addWidget(self.type_filter)
        lay.addLayout(row)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("nxRelationsSearch")
        self.search.setPlaceholderText("Search relations")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh())
        lay.addWidget(self.search)
        self.isolate = QtWidgets.QCheckBox("Isolate relations of the selected curve")
        self.isolate.setObjectName("nxRelationsIsolate")
        self.isolate.toggled.connect(lambda _on: self.follow_selection(force=True))
        lay.addWidget(self.isolate)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("nxRelationsTree")
        self.tree.setHeaderLabels(["Relation", "Status"])
        self.tree.setStyleSheet(_table_style())
        self.tree.setAlternatingRowColors(True)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        lay.addWidget(self.tree, 1)
        buttons = QtWidgets.QHBoxLayout()
        self.delete_button = QtWidgets.QPushButton("Delete")
        self.delete_button.setObjectName("nxRelationsDelete")
        self.delete_button.clicked.connect(self._delete)
        self.toggle_button = QtWidgets.QPushButton("Driving / Reference")
        self.toggle_button.setObjectName("nxRelationsToggle")
        self.toggle_button.setToolTip("Toggle the selected dimension between driving and reference")
        self.toggle_button.clicked.connect(self._toggle)
        self.refresh_button = QtWidgets.QPushButton("Refresh")
        self.refresh_button.setObjectName("nxRelationsRefresh")
        self.refresh_button.clicked.connect(lambda: self.on_refresh() if self.on_refresh else None)
        for button in (self.delete_button, self.toggle_button, self.refresh_button):
            buttons.addWidget(button)
        lay.addLayout(buttons)
        self.set_rows(rows)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.follow_selection)
        self.timer.start()

    def follow_selection(self, force=False):
        """Isolate the curve selected now, not the one selected at the last Refresh."""
        if self.curve_provider is None:
            if force:
                self.refresh()
            return
        if not force and not (self.isolate.isChecked() and self.isVisible()):
            return
        curve = self.curve_provider()
        if force or curve != self._seen:
            self._seen = self.isolate_curve = curve
            self.refresh()

    def set_rows(self, rows, dof_text=""):
        self._rows = list(rows)
        if dof_text:
            self.dof_label.setText(dof_text)
        types = sorted({core.relation_name(r.get("type")) for r in self._rows})
        current = self.type_filter.currentData()
        self.type_filter.blockSignals(True)
        self.type_filter.clear()
        self.type_filter.addItem("All Types", None)
        for name in types:
            self.type_filter.addItem(name, name)
        i = self.type_filter.findData(current)
        self.type_filter.setCurrentIndex(i if i >= 0 else 0)
        self.type_filter.blockSignals(False)
        self.refresh()

    def visible_rows(self):
        curve = self.isolate_curve if self.isolate.isChecked() else None
        return core.filter_relations(self._rows, self.filter.currentData(),
                                     self.type_filter.currentData(), curve,
                                     self.search.text())

    def refresh(self):
        self.tree.clear()
        for label, rows in core.group_relations(self.visible_rows()):
            group = QtWidgets.QTreeWidgetItem([f"{label} ({len(rows)})", ""])
            group.setFlags(group.flags() & ~Qt.ItemIsSelectable)
            self.tree.addTopLevelItem(group)
            for row in rows:
                item = QtWidgets.QTreeWidgetItem(
                    [core.relation_label(row), core.relation_status(row)])
                item.setData(0, Qt.UserRole, row["index"])
                if core.relation_status(row) in ("conflicting", "redundant", "malformed"):
                    item.setForeground(1, QtGuiColor("#B00020"))
                group.addChild(item)
            group.setExpanded(True)
        self.tree.resizeColumnToContents(0)
        self._sync_buttons()

    def current_index(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def select_index(self, index):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                if group.child(j).data(0, Qt.UserRole) == index:
                    self.tree.setCurrentItem(group.child(j))
                    return True
        return False

    def _row(self, index):
        return next((r for r in self._rows if r["index"] == index), None)

    def _sync_buttons(self):
        row = self._row(self.current_index())
        self.delete_button.setEnabled(row is not None)
        self.toggle_button.setEnabled(
            row is not None and core.is_dimension(row.get("type")))

    def _clicked(self, item, _column=0):
        index = item.data(0, Qt.UserRole)
        self._sync_buttons()
        if index is not None and self.on_select:
            self.on_select(self._row(index))
            if self.curve_provider is not None:
                # the highlight this made is not the user picking another curve
                self._seen = self.curve_provider()

    def _double_clicked(self, item, _column=0):
        index = item.data(0, Qt.UserRole)
        if index is not None and self.on_edit:
            self.on_edit(self._row(index))

    def _delete(self):
        index = self.current_index()
        if index is not None and self.on_delete:
            self.on_delete(index)

    def _toggle(self):
        row = self._row(self.current_index())
        if row is not None and self.on_toggle:
            self.on_toggle(row["index"], not row.get("driving", True))


def QtGuiColor(hex_value):
    from .qt import QtGui
    return QtGui.QColor(hex_value)


# ------------------------------------------------------------------ dimension dialog
class DimensionDialogWidget(QtWidgets.QWidget):
    """NX's dimension dialog: method, value, driving/reference, tolerance,
    expression (linked to Expressions), name, scale-to-first-dimension."""

    def __init__(self, values, expression_names=(), first_driving=False, parent=None):
        super().__init__(parent)
        self.setObjectName("NXDimensionDialog")
        self._type = values.get("type", "Distance")
        dlg = BlockDialog("Dimension")
        self.dialog = dlg
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(dlg)
        section = dlg.add_section("Dimension")
        self.method = QtWidgets.QComboBox()
        self.method.setObjectName("nxDimMethod")
        self.method.setAccessibleName("Measurement method")
        self._method_values = values.get("method_values")
        current = values.get("method") or core.method_of(self._type)
        for key, label in core.METHODS.get(self._type, ()):
            if self._method_values is None or key == current or key in self._method_values:
                self.method.addItem(label, key)
        i = self.method.findData(values.get("method") or core.method_of(self._type))
        self.method.setCurrentIndex(i if i >= 0 else 0)
        section.add_row("Method", self.method)
        unit = "deg" if self._type == "Angle" else "mm"
        self.value = LengthField("nxDimValue", parent=self, unit=unit)
        if values.get("value") is not None:
            self.value.set_value_mm(values["value"])
        section.add_row("Value", self.value)
        self.driving = QtWidgets.QComboBox()
        self.driving.setObjectName("nxDimDriving")
        self.driving.setAccessibleName("Driving or reference")
        self.driving.addItem("Driving", True)
        self.driving.addItem("Reference", False)
        self.driving.setCurrentIndex(0 if values.get("driving", True) else 1)
        section.add_row("Dimension Type", self.driving)
        self.scale_first = QtWidgets.QCheckBox(
            "Scale the whole sketch to this first dimension")
        self.scale_first.setObjectName("nxDimScaleFirst")
        self.scale_first.setChecked(bool(first_driving))
        self.scale_first.setEnabled(bool(first_driving))
        self.scale_first.setToolTip(
            "NX scales a freshly drawn profile to its first driving dimension, "
            "keeping its proportions" if first_driving else
            "The sketch already has a driving dimension, so it does not scale")
        section.add_widget(self.scale_first)
        section = dlg.add_section("Tolerance")
        self.tolerance_type = QtWidgets.QComboBox()
        self.tolerance_type.setObjectName("nxDimToleranceType")
        self.tolerance_type.setAccessibleName("Tolerance type")
        for key, label in core.TOLERANCE_TYPES:
            self.tolerance_type.addItem(label, key)
        i = self.tolerance_type.findData(values.get("tolerance_type") or "none")
        self.tolerance_type.setCurrentIndex(i if i >= 0 else 0)
        section.add_row("Tolerance Type", self.tolerance_type)
        self.upper = LengthField("nxDimUpper", parent=self, unit=unit)
        self.lower = LengthField("nxDimLower", parent=self, unit=unit)
        if values.get("upper") is not None:
            self.upper.set_value_mm(values["upper"])
        if values.get("lower") is not None:
            self.lower.set_value_mm(values["lower"])
        section.add_row("Upper / + / Max", self.upper)
        section.add_row("Lower / − / Min", self.lower)
        self.tolerance_type.currentIndexChanged.connect(lambda _i: self._sync())
        section = dlg.add_section("Expression")
        self.expression = QtWidgets.QComboBox()
        self.expression.setObjectName("nxDimExpression")
        self.expression.setAccessibleName("Expression")
        self.expression.setEditable(True)
        self.expression.addItem("", "")
        for name in expression_names:
            self.expression.addItem(f"Expressions.{name}", f"Expressions.{name}")
        self.expression.setCurrentText(values.get("expression") or "")
        section.add_row("Formula", self.expression)
        section.add_widget(_hint(
            "Link to the Expressions dialog (Ctrl+E) as Expressions.name, or type "
            "a formula. A reference dimension cannot be expression-driven."))
        self.name = QtWidgets.QLineEdit(values.get("name") or "")
        self.name.setObjectName("nxDimName")
        self.name.setPlaceholderText("Dimension name (optional)")
        section.add_row("Name", self.name)
        dlg.finish(note=core.not_offered_note())
        self._method = self.method.currentData()
        self.method.currentIndexChanged.connect(lambda _i: self._method_changed())
        for widget in (self.method, self.driving):
            widget.currentIndexChanged.connect(lambda _i: self._sync())
        self.expression.editTextChanged.connect(lambda _t: self._sync())
        self.name.textChanged.connect(lambda _t: self._sync())
        self.value.changed.connect(self._sync)
        self.upper.changed.connect(self._sync)
        self.lower.changed.connect(self._sync)
        self._sync()

    def _method_changed(self):
        """Value (and formula) stay the same size when the method changes what they mean."""
        old, new = self._method, self.method.currentData()
        self._method = new
        factor = {("radius", "diameter"): 2.0, ("diameter", "radius"): 0.5}.get((old, new))
        if factor:
            value = self.value.value_mm()
            if value is not None:
                self.value.set_value_mm(value * factor)
            text = self.expression.currentText().strip()
            if text:
                self.expression.setCurrentText(core.scaled_expression(text, factor))
        elif self._method_values and new in self._method_values:
            self.value.set_value_mm(self._method_values[new])

    def values(self):
        tol = self.tolerance_type.currentData()
        return {
            "type": core.METHOD_TYPE.get(self.method.currentData(), self._type),
            "method": self.method.currentData(),
            "value": self.value.value_mm(),
            "driving": bool(self.driving.currentData()),
            "scale_first": self.scale_first.isChecked(),
            "tolerance_type": tol,
            "upper": self.upper.value_mm() if tol != "none" else None,
            "lower": self.lower.value_mm() if tol not in ("none", "symmetric") else None,
            "expression": self.expression.currentText().strip(),
            "name": self.name.text().strip(),
        }

    def problems(self):
        return core.validate_dimension(self.values())

    def _sync(self):
        tol = self.tolerance_type.currentData()
        self.upper.setEnabled(tol != "none")
        self.lower.setEnabled(tol not in ("none", "symmetric"))
        problems = self.problems()
        if problems:
            self.dialog.set_status("error", "; ".join(problems))
        else:
            text = core.tolerance_text(self.values())
            self.dialog.set_status("ok", "Ready" + (f" — tolerance {text}" if text else ""))


# ------------------------------------------------------------------ inference settings
class InferenceSettingsWidget(QtWidgets.QWidget):
    """NX inference toggles, persisted in the profile (nxstyle.json)."""

    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXInferenceSettings")
        dlg = BlockDialog("Inference Settings")
        self.dialog = dlg
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(dlg)
        section = dlg.add_section("Infer While Drawing")
        current = core.normalize_inference(settings)
        self.boxes = {}
        for key, label, _types in core.INFERENCE_KINDS:
            box = QtWidgets.QCheckBox(label)
            box.setObjectName(f"nxInference_{key}")
            box.setChecked(current[key])
            self.boxes[key] = box
            section.add_widget(box)
        section.add_widget(_hint(
            "These govern the relations NXStyle infers for typed points and "
            "repairs after a curve tool. Not governed here (host-controlled): "
            "the host's own auto-constraints inside a clicked Profile segment, "
            "its snap inference, and inference preview glyphs, which are not "
            "offered."))
        dlg.finish()
        dlg.set_status("info", "Saved in this profile (nxstyle.json: sketch_inference)")

    def values(self):
        return {key: box.isChecked() for key, box in self.boxes.items()}


# ------------------------------------------------------------------ Pattern Curve dialog
class PatternCurveWidget(QtWidgets.QWidget):
    """NX Pattern Curve: rectangular, circular and general (point-set) layouts."""

    def __init__(self, selected=(), parent=None):
        super().__init__(parent)
        self.setObjectName("NXPatternCurve")
        dlg = BlockDialog("Pattern Curve")
        self.dialog = dlg
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(dlg)
        section = dlg.add_section("Layout")
        self.selected_label = QtWidgets.QLabel(
            f"{len(selected)} curve(s) selected" if selected
            else "Select the curves to pattern in the sketch")
        self.selected_label.setObjectName("nxPatternSelected")
        section.add_widget(self.selected_label)
        self.layout = QtWidgets.QComboBox()
        self.layout.setObjectName("nxPatternLayout")
        self.layout.setAccessibleName("Pattern layout")
        for key, label in (("rectangular", "Rectangular"), ("circular", "Circular"),
                           ("general", "General (Point Set)")):
            self.layout.addItem(label, key)
        self.layout.currentIndexChanged.connect(lambda _i: self._sync())
        section.add_row("Layout", self.layout)
        self.columns = self._spin("nxPatternColumns", 1, 999, 3)
        self.rows = self._spin("nxPatternRows", 1, 999, 1)
        self.dx = LengthField("nxPatternDx", parent=self)
        self.dx.set_value_mm(10)
        self.dy = LengthField("nxPatternDy", parent=self)
        self.dy.set_value_mm(10)
        section.add_row("Columns", self.columns)
        section.add_row("Rows", self.rows)
        section.add_row("Column Spacing", self.dx)
        section.add_row("Row Spacing", self.dy)
        self.count = self._spin("nxPatternCount", 2, 999, 4)
        self.total_angle = QtWidgets.QDoubleSpinBox()
        self.total_angle.setObjectName("nxPatternTotalAngle")
        self.total_angle.setRange(-3600, 3600)
        self.total_angle.setValue(360)
        self.total_angle.setSuffix(" °")
        self.spacing = QtWidgets.QDoubleSpinBox()
        self.spacing.setObjectName("nxPatternSpacing")
        self.spacing.setRange(0, 3600)
        self.spacing.setValue(0)
        self.spacing.setSuffix(" °")
        self.spacing.setToolTip("Angle between copies; 0 divides the total angle evenly")
        self.centre_x = LengthField("nxPatternCentreX", parent=self)
        self.centre_y = LengthField("nxPatternCentreY", parent=self)
        section.add_row("Instances (incl. original)", self.count)
        section.add_row("Total Angle", self.total_angle)
        section.add_row("Angle Between Copies", self.spacing)
        section.add_row("Centre XC", self.centre_x)
        section.add_row("Centre YC", self.centre_y)
        self.points = QtWidgets.QLineEdit()
        self.points.setObjectName("nxPatternPoints")
        self.points.setPlaceholderText("Offsets as x,y; x,y — e.g. 20,0; 0,15; 20,15")
        section.add_row("Points", self.points)
        dlg.finish(note="Copies keep an Equal relation to the original where the "
                        "solver allows; copy positions are not dimensioned "
                        "(NX pattern relations have no host equivalent).")
        for widget in (self.columns, self.rows, self.count, self.total_angle,
                       self.spacing):
            widget.valueChanged.connect(lambda _v: self._sync())
        self.points.textChanged.connect(lambda _t: self._sync())
        self._sync()

    @staticmethod
    def _spin(name, low, high, value):
        spin = QtWidgets.QSpinBox()
        spin.setObjectName(name)
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    def set_selected(self, selected):
        self.selected_label.setText(
            f"{len(selected)} curve(s) selected" if selected
            else "Select the curves to pattern in the sketch")
        self._sync(selected=selected)

    def params(self):
        return {"columns": self.columns.value(), "rows": self.rows.value(),
                "dx": self.dx.value_mm(), "dy": self.dy.value_mm(),
                "count": self.count.value(),
                "total_angle": self.total_angle.value(),
                "spacing": self.spacing.value() or None,
                "centre": (self.centre_x.value_mm() or 0.0,
                           self.centre_y.value_mm() or 0.0),
                "points": self.points.text()}

    def transforms(self):
        return core.pattern_transforms(self.layout.currentData(), self.params())

    def _sync(self, selected=None):
        layout = self.layout.currentData()
        for widget, layouts in ((self.columns, ("rectangular",)),
                                (self.rows, ("rectangular",)),
                                (self.dx, ("rectangular",)), (self.dy, ("rectangular",)),
                                (self.count, ("circular",)),
                                (self.total_angle, ("circular",)),
                                (self.spacing, ("circular",)),
                                (self.centre_x, ("circular",)),
                                (self.centre_y, ("circular",)),
                                (self.points, ("general",))):
            widget.setEnabled(layout in layouts)
        transforms, problems = self.transforms()
        if selected is not None and not selected:
            problems = ["select the curves to pattern first"] + problems
        if problems:
            self.dialog.set_status("error", "; ".join(problems))
        else:
            self.dialog.set_status(
                "ok", f"Ready — {len(transforms)} cop{'y' if len(transforms) == 1 else 'ies'} "
                      "of each selected curve")


# ------------------------------------------------------------------ Project Curve dialog
class ProjectCurveWidget(QtWidgets.QWidget):
    """NX Project Curve: reference by default, defining as the explicit option."""

    def __init__(self, selected=(), parent=None):
        super().__init__(parent)
        self.setObjectName("NXProjectCurve")
        dlg = BlockDialog("Project Curve")
        self.dialog = dlg
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(dlg)
        section = dlg.add_section("Project")
        self.selected_label = QtWidgets.QLabel()
        self.selected_label.setObjectName("nxProjectSelected")
        self.selected_label.setWordWrap(True)
        section.add_widget(self.selected_label)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName("nxProjectMode")
        self.mode.setAccessibleName("Projected curve type")
        self.mode.addItem("Reference (NX default)", False)
        self.mode.addItem("Defining (part of the profile)", True)
        section.add_row("Curve Type", self.mode)
        self.intersection = QtWidgets.QCheckBox("Intersection curve (host option)")
        self.intersection.setObjectName("nxProjectIntersection")
        section.add_widget(self.intersection)
        self.region_copy = QtWidgets.QCheckBox(
            "Also make a defining region-boundary copy")
        self.region_copy.setObjectName("nxProjectRegionCopy")
        self.region_copy.setToolTip(
            "A defining copy held on the projection by relations, to trim a "
            "crossing curve to and pick as an Extrude section boundary")
        section.add_widget(self.region_copy)
        section.add_widget(_hint(
            "Pick edges in the graphics window, then OK (or MB2). Reference "
            "curves guide relations without joining the profile. Not offered: "
            "silhouette projection and general region picking across "
            "intersecting curves; a projected curve breaks if a modelling "
            "change renames its source edge (host toponaming)."))
        dlg.finish()
        self.set_selected(selected)

    def set_selected(self, selected):
        self._selected = list(selected)
        self.selected_label.setText(
            "Selected: " + ", ".join(self._selected) if self._selected
            else "Select the edges to project in the graphics window")
        self.dialog.set_status(
            "ok" if self._selected else "info",
            "Ready" if self._selected else "Waiting for an edge pick")

    def values(self):
        return {"defining": bool(self.mode.currentData()),
                "intersection": self.intersection.isChecked(),
                "region_copy": self.region_copy.isChecked(),
                "selected": list(getattr(self, "_selected", []))}


# ------------------------------------------------------------------ floating dialog shell
class FloatingDialog(QtWidgets.QDialog):
    """A Block UI widget floating over the graphics window, MB2 = OK."""

    def __init__(self, title, widget, on_ok=None, on_cancel=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXFloatingDialog")
        self.setWindowTitle(title)
        self.widget = widget
        self.on_ok, self.on_cancel = on_ok, on_cancel
        self._done = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(widget)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        dialog = getattr(widget, "dialog", None)
        if dialog is not None:
            dialog.attach_buttons(self.buttons)
        self.setMinimumWidth(340)

    def accept(self):
        if self.on_ok is not None:
            try:
                if self.on_ok() is False:
                    return
            except Exception as e:
                dialog = getattr(self.widget, "dialog", None)
                if dialog is not None:
                    dialog.set_status("error", str(e))
                else:
                    QtWidgets.QMessageBox.warning(self, self.windowTitle(), str(e))
                return
        self._done = True
        super().accept()

    def reject(self):
        if not self._done and self.on_cancel is not None:
            try:
                self.on_cancel()
            except Exception:
                pass
        self._done = True
        super().reject()


# ------------------------------------------------------------------ host wiring
HISTORY = []
_open = {"dialog": None, "relations_dock": None, "relations": None}


def _status(text, ms=6000):
    try:
        import FreeCADGui as Gui
        Gui.getMainWindow().statusBar().showMessage(text, ms)
    except Exception:
        pass


def _edited_sketch():
    from .sketch_ui import edited_sketch
    return edited_sketch()


def _show(dialog):
    import FreeCADGui as Gui
    old = _open.get("dialog")
    if old is not None:
        try:
            old.close()
        except Exception:
            pass
    _open["dialog"] = dialog
    main = Gui.getMainWindow()
    dialog.setParent(main, Qt.Dialog)
    dialog.adjustSize()
    if main is not None:
        centre = main.geometry().center()
        dialog.move(max(0, centre.x() - dialog.width() // 2),
                    max(0, centre.y() - dialog.height() // 2))
    dialog.show()
    dialog.raise_()
    return dialog


def _close_dialog():
    """Close the open dialog (which cancels it) before a constraint index is read or made."""
    old, _open["dialog"] = _open.get("dialog"), None
    if old is not None:
        try:
            old.close()
        except Exception:
            pass


def expression_names(doc):
    try:
        from . import expressions_host
        sheet = expressions_host.find_sheet(doc)
        return [r["name"] for r in expressions_host.read_rows(sheet)] if sheet else []
    except Exception:
        return []


def open_dimension_dialog(sk, index, created=False):
    """The NX dimension dialog for a constraint; Cancel removes a just-created
    Rapid Dimension, OK applies as one undo step."""
    from . import sketch_parity_host as host
    key = host.constraint_key(sk, index)
    old = _open.get("dialog")
    if old is not None and getattr(old, "nx_dimension", None) == (sk.Name, key) and old.isVisible():
        old.raise_()                        # already open on this dimension
        return old
    _close_dialog()                         # cancelling a new dimension moves the later indices
    index = host.find_constraint(sk, index, key)
    if index is None:
        _status("That dimension is no longer in the sketch")
        return None
    values = host.dimension_values(sk, index)
    rows = host.constraint_rows(sk)
    # scale-to-first is for setting the first dimension on a fresh profile,
    # not for later edits of that dimension (those solve normally)
    first = created and core.first_driving_dimension(rows, exclude=index)
    widget = DimensionDialogWidget(values, expression_names(sk.Document), first)

    def on_ok():
        now = host.find_constraint(sk, index, key)
        if now is None:
            raise ValueError("this dimension was deleted or changed since the dialog opened; "
                             "nothing was changed")
        edit = widget.values()
        report = host.apply_dimension(sk, now, edit,
                                      scale_first=edit.pop("scale_first", True))
        HISTORY.append({"dimension": report, "values": edit})
        note = (f" — sketch scaled ×{report['scaled']:g} to the first dimension"
                if report.get("scaled") else "")
        _status(f"Dimension {core.relation_label(host.constraint_rows(sk)[report['index']])}{note}")
        refresh_relations()
        return True

    def on_cancel():
        if created:
            now = host.find_constraint(sk, index, key)
            if now is None:
                _status("Rapid Dimension cancelled; its dimension had already been deleted or changed")
            else:
                host.delete_relation(sk, now)
                _status("Rapid Dimension cancelled; the dimension was removed")
        refresh_relations()

    dialog = _show(FloatingDialog("Dimension", widget, on_ok, on_cancel))
    dialog.nx_dimension = (sk.Name, key)
    return dialog


def _selection_picks(sk):
    """(dimension index or None, rapid picks, selected curve GeoIds)."""
    import FreeCADGui as Gui
    from . import sketch_core as sketch_core
    dimension, picks, curves = None, [], []
    for sel in Gui.Selection.getSelectionEx():
        if sel.Object != sk:
            continue
        for sub in sel.SubElementNames:
            ci = sketch_core.constraint_id(sub)
            if ci is not None:
                dimension = ci
                continue
            geo = sketch_core.geo_id(sub)
            if geo is not None and geo >= 0:
                curves.append(geo)
                kind = {"Part::GeomLineSegment": "line", "Part::GeomCircle": "circle",
                        "Part::GeomArcOfCircle": "arc"}.get(sk.Geometry[geo].TypeId, "curve")
                picks.append((geo, kind))
            elif sub.startswith("Vertex"):
                try:
                    geo, pos = sk.getGeoVertexIndex(int(sub[6:]) - 1)
                    picks.append(((geo, int(pos)), "point"))
                    if geo >= 0:
                        curves.append(geo)
                except Exception:
                    pass
    return dimension, picks, curves


def rapid_dimension(sk=None):
    """NX Rapid Dimension (D): dimension the selection, or arm a pick."""
    from . import sketch_parity_host as host
    sk = sk or _edited_sketch()
    if sk is None:
        _status("Rapid Dimension: open a sketch first")
        return None
    dimension, picks, _curves = _selection_picks(sk)
    if dimension is not None and core.is_dimension(sk.Constraints[dimension].Type):
        return open_dimension_dialog(sk, dimension)
    spec, method = core.rapid_dimension_spec(picks)
    if spec is not None:
        _close_dialog()
        report = host.create_dimension(sk, spec)
        return open_dimension_dialog(sk, report["index"], created=True)
    _status("Rapid Dimension: select a line, circle, two points, or a point and a line")
    guard.arm_rapid(sk)
    return None


def _first_selected_curve():
    sk = _edited_sketch()
    curves = _selection_picks(sk)[2] if sk is not None else []
    return curves[0] if curves else None


def refresh_relations():
    widget = _open.get("relations")
    if widget is None:
        return
    sk = _edited_sketch()
    if sk is None:
        widget.set_rows([], "No sketch in edit — open a sketch to browse its relations")
        return
    from . import sketch_parity_host as host
    widget._seen = widget.isolate_curve = _first_selected_curve()
    widget.set_rows(host.constraint_rows(sk), host.dof_status(sk)["phrase"])


def open_relations_browser():
    import FreeCADGui as Gui
    from . import sketch_parity_host as host
    dock = _open.get("relations_dock")
    if dock is not None:
        dock.show()
        dock.raise_()
        refresh_relations()
        return dock

    def on_select(row):
        sk = _edited_sketch()
        if sk is None or row is None:
            return
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(sk, f"Constraint{row['index'] + 1}")
        for geo in row.get("geos", []):
            if geo >= 0:
                Gui.Selection.addSelection(sk, f"Edge{geo + 1}")
            elif geo < -2:
                Gui.Selection.addSelection(sk, f"ExternalEdge{-geo - 2}")

    def on_delete(index):
        sk = _edited_sketch()
        if sk is not None:
            host.delete_relation(sk, index)
            _status("Relation deleted")
            refresh_relations()

    def on_toggle(index, driving):
        sk = _edited_sketch()
        if sk is not None:
            host.set_relation_driving(sk, index, driving)
            _status("Dimension is now " + ("driving" if driving else "reference"))
            refresh_relations()

    def on_edit(row):
        sk = _edited_sketch()
        if sk is not None and row is not None and core.is_dimension(row.get("type")):
            open_dimension_dialog(sk, row["index"])

    widget = RelationsBrowserWidget(on_select=on_select, on_delete=on_delete,
                                    on_toggle=on_toggle, on_refresh=refresh_relations,
                                    on_edit=on_edit,
                                    curve_provider=_first_selected_curve)
    _open["relations"] = widget
    dock = QtWidgets.QDockWidget("Relations Browser", Gui.getMainWindow())
    dock.setObjectName("NXRelationsDock")
    dock.setWidget(widget)
    Gui.getMainWindow().addDockWidget(Qt.RightDockWidgetArea, dock)
    _open["relations_dock"] = dock
    dock.show()
    refresh_relations()
    return dock


def open_inference_settings():
    import json
    from . import config
    widget = InferenceSettingsWidget(config.get().get("sketch_inference"))

    def on_ok():
        values = widget.values()
        path = config.user_file()
        data = {}
        if os.path.isfile(path):
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        data["sketch_inference"] = values
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        config.load()
        HISTORY.append({"inference": values})
        _status("Inference settings saved in this profile")
        return True

    return _show(FloatingDialog("Inference Settings", widget, on_ok))


def _selected_curves(sk):
    return _selection_picks(sk)[2]


def open_pattern_curve():
    from . import sketch_parity_host as host
    sk = _edited_sketch()
    if sk is None:
        _status("Pattern Curve: open a sketch first")
        return None
    widget = PatternCurveWidget(_selected_curves(sk))
    timer = QtCore.QTimer(widget)
    timer.setInterval(300)
    timer.timeout.connect(lambda: widget.set_selected(_selected_curves(sk)))
    timer.start()

    def on_ok():
        transforms, problems = widget.transforms()
        if problems:
            raise ValueError("; ".join(problems))
        made = host.pattern_curve(sk, _selected_curves(sk), transforms)
        HISTORY.append({"pattern_curve": made, "layout": widget.layout.currentData()})
        _status(f"Pattern Curve ({widget.layout.currentText()}): {len(made)} copies made")
        refresh_relations()
        return True

    dialog = _show(FloatingDialog("Pattern Curve", widget, on_ok))
    dialog.finished.connect(timer.stop)
    return dialog


def _project_selection(sk):
    """[(object name, sub, label)] selected outside the sketch, edges only."""
    import FreeCADGui as Gui
    out = []
    for sel in Gui.Selection.getSelectionEx():
        if sel.Object == sk:
            continue
        for sub in sel.SubElementNames:
            if sub.startswith("Edge"):
                out.append((sel.Object.Name, sub, f"{sub} of {sel.Object.Label}"))
    return out


def _start_project_tool(sk, defining):
    """Start the host's pick tool for edges outside the sketch: while a sketch is edited, FreeCAD takes a click on the
    model only with that tool running. The guard converts what it projects. False without such a tool."""
    from .ribbon import known_commands, resolve, trigger
    name = resolve(["Sketcher_CompExternal", "Sketcher_External"], known_commands())
    if not name:
        return False
    guard.arm_project(sk, defining)
    trigger(name)
    return True


def _stop_project_tool():
    from .ribbon import known_commands, trigger
    guard._end_project()
    if "Sketcher_StopOperation" in known_commands():
        trigger("Sketcher_StopOperation")


def open_project_curve():
    """Project Curve. Edges selected before are projected on OK. With none selected the pick tool runs while the
    dialog is open: a picked edge is projected at once, OK (MB2) keeps the picks with the chosen options, Cancel
    takes them away again."""
    from . import sketch_parity_host as host
    sk = _edited_sketch()
    if sk is None:
        _status("Project Curve: open a sketch first")
        return None
    _close_dialog()                         # an open Project Curve ends its own picks first
    first, before = host.external_count(sk), host.external_links(sk)
    picking = not _project_selection(sk)

    def picked():
        """Labels of the edges chosen so far."""
        if not picking:
            return [label for _o, _s, label in _project_selection(sk)]
        out = []
        for obj_name, sub in host.external_links(sk):
            if (obj_name, sub) not in before:
                obj = sk.Document.getObject(obj_name)
                out.append(f"{sub} of {obj.Label if obj is not None else obj_name}")
        return out
    widget = ProjectCurveWidget(picked())
    timer = QtCore.QTimer(widget)
    timer.setInterval(300)
    timer.timeout.connect(lambda: widget.set_selected(picked()))
    timer.start()

    def on_ok():
        values = widget.values()
        options = values["defining"], values["intersection"], values["region_copy"]
        if picking:
            _stop_project_tool()
            if host.external_count(sk) <= first:
                _start_project_tool(sk, values["defining"])
                raise ValueError("pick the edges to project in the graphics window first")
            made = host.finish_picked(sk, first, *options)
        else:
            picks = _project_selection(sk)
            if not picks:
                raise ValueError("select the edges to project first")
            made = host.project_curves(sk, [(obj_name, sub) for obj_name, sub, _label in picks], *options)
        HISTORY.append({"project_curve": made, "defining": values["defining"]})
        _status(f"Project Curve: {len(made)} curve(s) projected as "
                + ("defining" if values["defining"] else "reference") + " geometry")
        refresh_relations()
        return True

    def on_cancel():
        if picking:
            _stop_project_tool()
            host.cancel_picked(sk, first)

    dialog = _show(FloatingDialog("Project Curve", widget, on_ok, on_cancel))
    dialog.finished.connect(timer.stop)
    if picking and not _start_project_tool(sk, widget.values()["defining"]):
        _status("Project Curve: select the edges before the command; this FreeCAD has no pick tool for them")
    return dialog

# ------------------------------------------------------------------ guards
class SketchParityGuard(QtCore.QObject):
    """Application event filter + timers: dynamic-dimension Tab cycling and
    labelling for the host curve tools, double-click dimension editing,
    Rapid Dimension pick mode, MB2 = OK for the floating dialogs, and the
    Project Curve conversion watch. Never in the host tool's way on error."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = True
        self.tool = None
        self.rapid_sketch = None
        self.project = None            # (sketch, defining, external count, last pick at)
        self.stage = None              # "first" / "next" point of the running curve tool
        self.click = None              # [button, global pos, time] of a press still unmoved
        self.hooked = set()
        self.actions = []              # the hooked actions, kept so their wrappers live
        self.scanned = 0.0
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self.log = []

    # -- arming
    def arm_rapid(self, sk):
        self.rapid_sketch = sk

    def arm_project(self, sk, defining):
        from . import sketch_parity_host as host
        self.project = (sk, bool(defining), host.external_count(sk), time.monotonic())

    def _end_project(self):
        """The pick tool is over: convert what is still waiting, then stop watching."""
        if self.project is not None:
            try:
                self._poll_project()
            except Exception:
                pass
            self.project = None

    # -- which curve tool runs
    def hook_actions(self):
        """Connect to the Sketcher commands' actions. FreeCAD makes them only once the
        workbench loads, after install(), so this is repeated while sketching."""
        self.scanned = time.monotonic()
        try:
            import FreeCADGui as Gui
            names = Gui.listCommands()
        except Exception:
            return
        for name in names:
            if not name.startswith("Sketcher_"):
                continue
            try:
                actions = [(a.objectName() or name, a) for a in Gui.Command.get(name).getAction() or []]
            except Exception:
                continue
            if name.startswith("Sketcher_Comp"):
                try:
                    from .ribbon import command_action
                    own = command_action(name)      # a group's own button: what the ribbon triggers
                except Exception:
                    own = None
                if own is not None:
                    actions.append((name, own))
            for key, action in actions:
                try:
                    if key in self.hooked:
                        continue
                    action.triggered.connect(lambda _=False, n=key: self.note_tool(n))
                except Exception:
                    continue
                self.hooked.add(key)
                self.actions.append(action)

    def _rescan(self, age):
        if time.monotonic() - self.scanned > age and _edited_sketch() is not None:
            self.hook_actions()

    # -- polling: rapid pick, project conversion, dynamic field labelling
    def _poll(self):
        if not self.enabled:
            return
        try:
            self._rescan(2.0)
            self._poll_rapid()
            self._poll_project()
            self._label_dynamic_fields()
        except Exception:
            pass

    def _poll_rapid(self):
        if self.rapid_sketch is None:
            return
        sk = self.rapid_sketch
        if _edited_sketch() is not sk:
            self.rapid_sketch = None
            return
        dimension, picks, _curves = _selection_picks(sk)
        if dimension is not None and core.is_dimension(sk.Constraints[dimension].Type):
            self.rapid_sketch = None
            open_dimension_dialog(sk, dimension)
            return
        spec, _method = core.rapid_dimension_spec(picks)
        if spec is not None:
            self.rapid_sketch = None
            from . import sketch_parity_host as host
            report = host.create_dimension(sk, spec)
            open_dimension_dialog(sk, report["index"], created=True)

    def _poll_project(self):
        if self.project is None:
            return
        sk, defining, seen, last = self.project
        if time.monotonic() - last > 180:
            self.project = None
            return
        from . import sketch_parity_host as host
        count = host.external_count(sk)
        if count > seen:
            # every pick of the running tool, not only its first
            self.project = (sk, defining, count, time.monotonic())
            for i in range(seen, count):
                host.set_defining(sk, i, defining)
            self.log.append({"project_converted": list(range(seen, count)),
                             "defining": defining})
            _status("Project Curve: projected as "
                    + ("defining" if defining else "reference") + " geometry")
            refresh_relations()
        elif count < seen:
            self.project = (sk, defining, count, last)
        if _edited_sketch() != sk:
            self.project = None

    def _dynamic_fields(self):
        """The host tool's on-view fields in the edited sketch, or []."""
        sk = _edited_sketch()
        if sk is None:
            return sk, []
        try:
            import FreeCADGui as Gui
            from .sketch_ui import on_view_fields
            widget = Gui.ActiveDocument.ActiveView.graphicsView().viewport()
            return sk, on_view_fields(widget)
        except Exception:
            return sk, []

    @staticmethod
    def _profile_has_fields():
        """NXStyle's Profile fields are up: they handle their own labels and Tab."""
        profile = sys.modules.get(f"{__package__}.sketch_profile")
        guard_ = getattr(profile, "guard", None)
        return guard_ is not None and guard_.stage is not None

    def _positional_fields(self):
        """Does FreeCAD also show X and Y for a curve's first point?"""
        try:
            import FreeCAD as App
            from . import prefs
            return App.ParamGet(prefs.SKETCHER_TOOLS).GetInt("OnViewParameterVisibility", 1) == 2
        except Exception:
            return False

    def _stage_of(self, fields):
        """"first" (XC, YC) or "next" (the dimensions). Each stage shows its own widgets:
        a set not seen before is the other stage, and keeps that mark."""
        if not self._positional_fields():
            return "next"
        stage = next((f.property("nxStage") for f in fields if f.property("nxStage")), None)
        if stage is None:
            stage = "next" if self.stage == "first" else "first"
            for field in fields:
                field.setProperty("nxStage", stage)
        self.stage = stage
        return stage

    def _label_dynamic_fields(self):
        if self.tool is None or self._profile_has_fields():
            return
        _sk, fields = self._dynamic_fields()
        if not fields:
            return
        specs = core.dynamic_fields(self.tool, self._stage_of(fields))
        for field, (_key, label, unit) in zip(fields, specs):
            if field.property("nxDynamicLabel") != label:
                field.setProperty("nxDynamicLabel", label)
                field.setToolTip(f"{label} ({unit}) — type a value, Tab cycles "
                                 "the dynamic dimensions, Enter places the point")
                field.setAccessibleName(label)
                field.setStyleSheet(
                    f"border: 1px solid {theme.TOKENS['accent']}; "
                    f"background: {theme.TOKENS['panel']};")

    # -- events
    def eventFilter(self, obj, ev):
        if not self.enabled:
            return False
        try:
            return self._event(obj, ev)
        except Exception:
            return False

    def _event(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.ShortcutOverride:
            self._rescan(1.0)       # the key may start a tool before the next scan
            return False
        if t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                 QtCore.QEvent.MouseMove):
            self._watch_click(t, obj, ev)
        if t == QtCore.QEvent.MouseButtonDblClick and ev.button() == Qt.LeftButton \
                and self._in_graphics(obj):
            sk = _edited_sketch()
            if sk is not None:
                dimension = self._preselected_dimension(sk)
                if dimension is not None:
                    open_dimension_dialog(sk, dimension)
                    return True
        if t == QtCore.QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            self.rapid_sketch = None
            self._end_project()
            return False
        if t == QtCore.QEvent.KeyPress and ev.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            return self._tab(obj, ev)
        return False

    @staticmethod
    def _in_graphics(widget):
        while isinstance(widget, QtWidgets.QWidget):
            if isinstance(widget, QtWidgets.QMdiArea):
                return True
            widget = widget.parentWidget()
        return False

    @staticmethod
    def _global_pos(ev):
        at = getattr(ev, "globalPosition", None)
        return at().toPoint() if at is not None else ev.globalPos()

    def _watch_click(self, t, obj, ev):
        """A still MB2 or MB3 click in the graphics window: never consumed, since the
        same press may be the start of a rotate, pan or zoom."""
        if t == QtCore.QEvent.MouseButtonPress:
            if self.click is not None and ev.button() != self.click[0]:
                self.click = None                       # a zoom or pan chord
            elif ev.button() in (Qt.MiddleButton, Qt.RightButton) and self._in_graphics(obj):
                self.click = [ev.button(), self._global_pos(ev), time.monotonic()]
            return
        if self.click is None:
            return
        button, start, since = self.click
        moved = (self._global_pos(ev) - start).manhattanLength() \
            > QtWidgets.QApplication.startDragDistance()
        if moved:
            self.click = None
        elif t == QtCore.QEvent.MouseButtonRelease and ev.button() == button:
            self.click = None
            if time.monotonic() - since < 0.6:
                self._clicked_in_graphics(button)

    def _clicked_in_graphics(self, button):
        self._end_project()                             # MB2 or MB3 ends the pick tool
        if button == Qt.MiddleButton:
            self.rapid_sketch = None                    # NX: MB2 ends Rapid Dimension; a later click only selects
        dialog = _open.get("dialog")
        if button == Qt.MiddleButton and dialog is not None and dialog.isVisible():
            # after the view has seen the release, so it ends no tool OK starts
            QtCore.QTimer.singleShot(0, dialog.accept)

    def _preselected_dimension(self, sk):
        import FreeCADGui as Gui
        from . import sketch_core as sketch_core
        candidates = []
        try:
            pre = Gui.Selection.getPreselection()
            if pre.ObjectName == sk.Name:
                candidates += list(pre.SubElementNames)
        except Exception:
            pass
        dimension, _picks, _curves = _selection_picks(sk)
        if dimension is not None:
            return dimension
        for sub in candidates:
            ci = sketch_core.constraint_id(sub)
            if ci is not None and core.is_dimension(sk.Constraints[ci].Type):
                return ci
        return None

    def _tab(self, obj, ev):
        """Tab cycles the dynamic dimension fields while a curve tool runs.

        In a field, the host confirms/locks the typed value first (the event is
        not consumed); focus then moves to the next field. In the view, Tab
        enters the first field."""
        if self.tool is None or _edited_sketch() is None or self._profile_has_fields():
            return False
        _sk, fields = self._dynamic_fields()
        if not fields:
            return False
        step = -1 if ev.key() == Qt.Key_Backtab else 1
        focus = QtWidgets.QApplication.focusWidget()
        current = next((i for i, f in enumerate(fields)
                        if focus is f or focus is f.lineEdit()), None)
        if current is None:
            target = fields[0] if step > 0 else fields[-1]
            target.setFocus()
            target.lineEdit().selectAll()
            return True
        target = fields[(current + step) % len(fields)]

        def move():
            try:
                target.setFocus()
                target.lineEdit().selectAll()
            except RuntimeError:
                pass
        QtCore.QTimer.singleShot(0, move)
        return False

    def note_tool(self, name):
        """A sketch command started: remember curve tools for dynamic fields, and end
        the Project Curve watch when another drawing or editing tool takes over."""
        if any(word in name for word in ("External", "Projection", "Intersection")):
            return
        if name in core.DYNAMIC_TOOLS:
            self.tool, self.stage = name, None
        elif name.startswith(("Sketcher_Create", "Sketcher_Comp")):
            self.tool = None
        else:
            return
        self._end_project()


guard = None


def install():
    global guard
    if guard is None:
        guard = SketchParityGuard(QtWidgets.QApplication.instance())
        QtWidgets.QApplication.instance().installEventFilter(guard)
        guard.hook_actions()        # again while sketching: the actions come later
    return guard


# ------------------------------------------------------------------ commands
class _SketchCommand:
    MENU = "Sketch Command"
    TIP = ""
    ICON = "dimension.svg"
    RUN = staticmethod(lambda: None)

    def GetResources(self):
        return {"MenuText": self.MENU, "ToolTip": self.TIP,
                "Pixmap": _icon(self.ICON), "CmdType": "ForEdit"}

    def IsActive(self):
        return _edited_sketch() is not None

    def Activated(self):
        self.RUN()


class RapidDimension(_SketchCommand):
    MENU = "Rapid Dimension"
    TIP = ("Dimension the selected curve or points (NX: D); the NX dimension "
           "dialog sets method, value, driving/reference, tolerance, "
           "expression and name, scaling a fresh profile to its first dimension")
    ICON = "rapid-dimension.svg"
    RUN = staticmethod(lambda: rapid_dimension())


class RelationsBrowser(_SketchCommand):
    MENU = "Relations Browser"
    TIP = ("Browse sketch relations grouped by status; click to highlight, "
           "isolate by curve, delete, toggle driving/reference")
    ICON = "relations.svg"
    RUN = staticmethod(open_relations_browser)


class InferenceSettings(_SketchCommand):
    MENU = "Inference Settings"
    TIP = "Which relations are inferred while drawing (saved in this profile)"
    ICON = "inference.svg"
    RUN = staticmethod(open_inference_settings)


class PatternCurve(_SketchCommand):
    MENU = "Pattern Curve"
    TIP = "Pattern the selected curves: rectangular, circular or general layout"
    ICON = "pattern-curve.svg"
    RUN = staticmethod(open_pattern_curve)


class ProjectCurve(_SketchCommand):
    MENU = "Project Curve"
    TIP = ("Project edges into the sketch as reference geometry (NX default), "
           "or defining geometry for the profile")
    ICON = "project-curve.svg"
    RUN = staticmethod(open_project_curve)


COMMANDS = {
    "NXStyle_RapidDimension": RapidDimension(),
    "NXStyle_RelationsBrowser": RelationsBrowser(),
    "NXStyle_InferenceSettings": InferenceSettings(),
    "NXStyle_PatternCurve": PatternCurve(),
    "NXStyle_ProjectCurve": ProjectCurve(),
}
