# SPDX-License-Identifier: LGPL-2.1-or-later
"""The table of values the calculators share, and where what was typed in them is kept: with the part, or for the
session when no part is open."""

import json

from . import qt
from .qt import Qt, QtCore, QtWidgets

STORE = "NXCalculatorStore"
_session = {}


class ValueTable(QtWidgets.QTableWidget):
    """columns: (key, title, kind, default) with kind "text", "number" (blank allowed when the default is ""), a tuple
    of (value, words) to choose from, or "result", which only shows something."""

    changed = QtCore.Signal()

    def __init__(self, columns, parent=None):
        super().__init__(0, len(columns), parent)
        self.columns = columns
        self.setHorizontalHeaderLabels([c[1] for c in columns])
        self.verticalHeader().setDefaultSectionSize(30)
        self.itemChanged.connect(lambda _i: self.changed.emit())

    def add(self, values=None):
        r = self.rowCount()
        self.blockSignals(True)
        self.insertRow(r)
        for c, (key, _title, kind, default) in enumerate(self.columns):
            value = (values or {}).get(key, default)
            if isinstance(kind, tuple):
                box = QtWidgets.QComboBox(self)
                for v, words in kind:
                    box.addItem(words, v)
                box.setCurrentIndex(max(box.findData(value), 0))
                box.currentIndexChanged.connect(lambda _i: self.changed.emit())
                self.setCellWidget(r, c, box)
                continue
            item = QtWidgets.QTableWidgetItem(f"{value:.12g}" if isinstance(value, float) else str(value))
            if kind == "result":
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            if kind != "text":
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.setItem(r, c, item)
        self.blockSignals(False)
        self.changed.emit()

    def remove_chosen(self):
        rows = {i.row() for i in self.selectedIndexes()} or ({self.currentRow()} if self.currentRow() >= 0 else set())
        for r in sorted(rows, reverse=True):
            self.removeRow(r)
        if rows:
            self.changed.emit()

    def load(self, rows):
        self.blockSignals(True)
        self.setRowCount(0)
        self.blockSignals(False)
        for row in rows:
            self.blockSignals(True)
            self.add(row)
        self.blockSignals(False)
        self.changed.emit()

    def raw(self):
        """What is typed, as it is."""
        out = []
        for r in range(self.rowCount()):
            row = {}
            for c, (key, _title, kind, _default) in enumerate(self.columns):
                if kind == "result":
                    continue
                row[key] = self.cellWidget(r, c).currentData() if isinstance(kind, tuple) else (
                    self.item(r, c).text().strip() if self.item(r, c) is not None else "")
            out.append(row)
        return out

    def rows(self):
        """The values, numbers as numbers; ValueError names the cell that is not one."""
        out = []
        for r, row in enumerate(self.raw()):
            for key, title, kind, default in self.columns:
                if kind != "number":
                    continue
                text = row[key].replace(",", ".")
                if not text and default == "":
                    row[key] = None
                    continue
                try:
                    row[key] = float(text)
                except ValueError:
                    raise ValueError(f"Row {r + 1}, {title}: " + (f"{row[key]!r} is not a number" if text else "a number is missing"))
            out.append(row)
        return out

    def show_results(self, key, texts):
        c = next(i for i, col in enumerate(self.columns) if col[0] == key)
        self.blockSignals(True)
        for r in range(self.rowCount()):
            self.item(r, c).setText(texts[r] if r < len(texts) else "")
        self.blockSignals(False)


def _document():
    try:
        import FreeCAD as App
        return App.ActiveDocument
    except Exception:
        return None


def kept(key):
    """What was last typed in a calculator, or None."""
    doc = _document()
    holder = doc.getObject(STORE) if doc is not None else None
    text = getattr(holder, "Values", "") if holder is not None else ""
    return (json.loads(text) if text else {}).get(key) or _session.get(key)


def keep(key, values):
    _session[key] = values
    doc = _document()
    if doc is None:
        return
    holder = doc.getObject(STORE)
    now = json.loads(getattr(holder, "Values", "") or "{}") if holder is not None else {}
    if now.get(key) == values:
        return
    doc.openTransaction("Calculator Values")
    if holder is None:
        holder = doc.addObject("App::FeaturePython", STORE)
        holder.Label = "NX Calculator Values"
        holder.addProperty("App::PropertyString", "Values", "NXStyle", "What was typed in the tolerance calculators")
        if getattr(holder, "ViewObject", None) is not None and hasattr(holder.ViewObject, "ShowInTree"):
            holder.ViewObject.ShowInTree = False
    now[key] = values
    holder.Values = json.dumps(now)
    doc.commitTransaction()


class Calculator(QtWidgets.QDialog):
    """A calculator that stays open and answers as its values change. Subclasses give NAME, TITLE, EXAMPLE, form(layout)
    with self.table in it, values(), use(values) and solve() giving the report."""

    NAME, TITLE, EXAMPLE = "NXCalculator", "", {}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName(self.NAME)
        self.setWindowTitle(self.TITLE)
        self.resize(760, 560)
        self.last = None
        self._loading = True
        lay = QtWidgets.QVBoxLayout(self)
        self.form(lay)
        self.output = QtWidgets.QPlainTextEdit(self)
        self.output.setObjectName(self.NAME[:-6] + "Output" if self.NAME.endswith("Dialog") else self.NAME + "Output")
        self.output.setReadOnly(True)
        lay.addWidget(self.output, 1)
        row = QtWidgets.QHBoxLayout()
        self.button(row, "Add Row", lambda: self.table.add())
        self.button(row, "Remove Row", self.table.remove_chosen)
        self.button(row, "Example", lambda: self._load(self.EXAMPLE))
        row.addStretch(1)
        self.button(row, "Copy Report", lambda: qt.copy_text(self.output.toPlainText()))
        self.button(row, "Close", self.close)
        lay.addLayout(row)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.typed)
        self.table.changed.connect(self.later)
        self._load(kept(self.NAME) or self.EXAMPLE)

    def button(self, row, text, act):
        b = QtWidgets.QPushButton(text, self)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _on=False: act())
        row.addWidget(b)
        return b

    def _load(self, values):
        self._loading = True
        try:
            self.use(values)
        finally:
            self._loading = False
        self.compute()

    def later(self, *_):
        if not self._loading:
            self._timer.start()

    def typed(self):
        self.compute()
        keep(self.NAME, self.values())

    def done(self, result):
        if self._timer.isActive():                          # typed just before it is closed
            self._timer.stop()
            self.typed()
        super().done(result)

    def compute(self):
        try:
            self.last, text = self.solve()
        except Exception as e:
            self.last, text = None, str(e) or type(e).__name__
        self.output.setPlainText(text)
        return self.last
