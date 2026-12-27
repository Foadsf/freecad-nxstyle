# SPDX-License-Identifier: LGPL-2.1-or-later
"""The NX Measure dialog: results inferred from the selection, kept or replaced.

The shell/commands feed it plain (label, value, unit) rows from measure_core.infer over
the current selection; the dialog owns the result list, the Keep Measurements toggle and
the units. It is modeless in NX and here: pick, measure, pick again.
"""

from . import measure_core as core
from .customize_ui import polish
from .qt import QtWidgets


class MeasureDialog(QtWidgets.QDialog):
    def __init__(self, on_measure=None, parent=None):
        super().__init__(parent)
        self.on_measure = on_measure          # () -> [(label, value, unit)]
        self.rows = []                        # raw rows, reformatted when units change
        self.setObjectName("NXMeasureDialog")
        self.setWindowTitle("Measure")
        self.resize(420, 460)
        root = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel("Select one or two objects (point, edge, face, body), then "
                                "Measure Selection. Distance, angle, radius, area and volume "
                                "are inferred from what is selected, as in NX.")
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.results = QtWidgets.QListWidget()
        self.results.setObjectName("NXMeasureResults")
        self.results.setAccessibleName("Measurement results")
        root.addWidget(self.results, 1)
        row = QtWidgets.QHBoxLayout()
        self.keep = QtWidgets.QCheckBox("Keep Measurements")
        self.keep.setToolTip("Append each measurement to the list instead of replacing it")
        self.keep.setAccessibleName("Keep Measurements")
        row.addWidget(self.keep)
        row.addStretch(1)
        row.addWidget(QtWidgets.QLabel("Units"))
        self.units = QtWidgets.QComboBox()
        self.units.setAccessibleName("Measurement units")
        self.units.setToolTip("Millimetres or inches for lengths, areas and volumes")
        self.units.addItem("mm", "mm")
        self.units.addItem("inch", "inch")
        self.units.currentIndexChanged.connect(lambda _i: self._render())
        row.addWidget(self.units)
        root.addLayout(row)
        buttons = QtWidgets.QHBoxLayout()
        self.measure_button = QtWidgets.QPushButton("Measure Selection")
        self.measure_button.setToolTip("Measure what is selected now")
        self.measure_button.setAccessibleName("Measure Selection")
        self.measure_button.setDefault(True)
        self.measure_button.clicked.connect(self.measure_now)
        buttons.addWidget(self.measure_button)
        copy = QtWidgets.QPushButton("Copy Results")
        copy.setToolTip("Copy the result list as text")
        copy.clicked.connect(self._copy)
        buttons.addWidget(copy)
        clear = QtWidgets.QPushButton("Clear")
        clear.setToolTip("Clear the result list")
        clear.clicked.connect(self.clear)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)
        polish(self, self.measure_button)

    def measure_now(self):
        rows = list(self.on_measure() or []) if self.on_measure else []
        if not rows:
            rows = [("Nothing measurable selected", None, "")]
        self.add_rows(rows)
        return rows

    def add_rows(self, rows):
        if self.keep.isChecked() and self.rows:
            self.rows.append(("—", None, ""))
        elif not self.keep.isChecked():
            self.rows = []
        self.rows += list(rows)
        self._render()

    def clear(self):
        self.rows = []
        self._render()

    def _render(self):
        self.results.clear()
        display = self.units.currentData() or "mm"
        for label, value, unit in self.rows:
            text = label if value is None else f"{label}: {core.format_value(value, unit, display)}"
            self.results.addItem(QtWidgets.QListWidgetItem(text))
        if self.results.count():
            self.results.scrollToBottom()

    def result_text(self):
        return "\n".join(self.results.item(i).text() for i in range(self.results.count()))

    def _copy(self):
        QtWidgets.QApplication.clipboard().setText(self.result_text())
