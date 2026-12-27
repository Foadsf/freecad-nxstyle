# SPDX-License-Identifier: LGPL-2.1-or-later
"""The window every body analysis uses: pick the body in the model or the tree, change the settings and see the
result at once, click a row to see where it is, click the model to see its row.

It stays open while you work, follows the part when it changes, and leaves nothing behind when it is closed.
"""

import re

import FreeCAD as App

from . import modeless, qt
from .qt import Qt, QtCore, QtGui, QtWidgets

VALUE, PLACE = 0x100, 0x101       # item data: Qt.UserRole and the next
SLOW = 2.0              # seconds: an analysis that takes longer waits for Update when the part changes


class Target:
    """A body as it stands in the model: shape in the coordinates of the document, also inside an assembly."""

    def __init__(self, root, path, obj, shape):
        self.document = root.Document.Name
        self.root, self.path, self.obj, self.shape = root.Name, path, obj, shape
        self.label = obj.Label

    def key(self):
        return self.document, self.root, self.path

    def again(self):
        """The same body now, or None when it is gone."""
        doc = App.listDocuments().get(self.document)
        root = doc.getObject(self.root) if doc is not None else None
        return at(root, self.path) if root is not None else None

    def element(self, sub):
        """The shape an element name stands for: "Face3" of this body."""
        name = (sub or "").split(".")[-1]
        for kind, items in (("Face", self.shape.Faces), ("Edge", self.shape.Edges)):
            if name.startswith(kind) and name[4:].isdigit() and int(name[4:]) <= len(items):
                return items[int(name[4:]) - 1]
        return None


def _body(obj):
    return obj is not None and obj.isDerivedFrom("PartDesign::Body")


def at(root, sub=""):
    """The body picked, from its top object and the path below it; None when it is nothing with a surface."""
    import Part
    names = (sub or "").split(".")[:-1]
    path, obj = "", root
    if not _body(root.getLinkedObject(True)):
        for name in names:
            below = root.getSubObject(path + name + ".", retType=1)
            if below is None:
                break
            path, obj = path + name + ".", below
            if _body(below.getLinkedObject(True)):
                break
    if not path and not _body(root.getLinkedObject(True)):
        owner = root                                       # picked in the tree: a feature stands for its body
        while owner is not None and not _body(owner):
            owner = owner.getParentGeoFeatureGroup()
        obj = root = owner or root
    try:
        shape = Part.getShape(root, path)
        if not path:
            outer = root.getParentGeoFeatureGroup()
            if outer is not None:
                shape = shape.copy()
                shape.Placement = outer.getGlobalPlacement().multiply(shape.Placement)
    except Exception:
        return None
    if shape is None or shape.isNull() or not shape.Faces:
        return None
    return Target(root, path, obj, shape)


def picked(solids=True):
    """The bodies selected now, in the order they were."""
    import FreeCADGui as Gui
    out = []
    for s in Gui.Selection.getSelectionEx("", 0):
        for sub in s.SubElementNames or ("",):
            target = at(s.Object, sub)
            if target is not None and (target.shape.Solids or not solids) and target.key() not in [t.key() for t in out]:
                out.append(target)
    return out


def bodies(doc, solids=True):
    """Every body shown in the document on its own, for the cases where only one can be meant."""
    out = []
    for obj in doc.Objects:
        if not (obj.isDerivedFrom("Part::Feature") or obj.isDerivedFrom("App::Link")) or not obj.Visibility:
            continue
        if _body(obj.getParentGeoFeatureGroup()):
            continue
        target = at(obj)
        if target is not None and (target.shape.Solids or not solids):
            out.append(target)
    return out


class Cell(QtWidgets.QTableWidgetItem):
    """A cell that sorts by its number when it has one."""

    def __init__(self, value, digits=3):
        text = value
        if isinstance(value, float):
            text = "\N{INFINITY}" if value == float("inf") else f"{value:.{digits}f}"
        super().__init__(str(text))
        self.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        if isinstance(value, (int, float)):
            self.setData(VALUE, float(value))
            self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        a, b = self.data(VALUE), other.data(VALUE)
        if a is not None and b is not None:
            return a < b
        return _natural(self.text()) < _natural(other.text())


def _natural(text):
    """Face2 before Face10."""
    return [(0, int(s), "") if s.isdigit() else (1, 0, s.lower()) for s in re.split(r"(\d+)", text) if s]


class Legend(QtWidgets.QWidget):
    """What the colours mean: stops are (text, (r, g, b)); blended says whether the colours run into each other."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stops, self.blended = [], True
        self.setMinimumHeight(38)
        self.hide()

    def show_stops(self, stops, blended=True):
        self.stops, self.blended = list(stops), blended
        self.setVisible(bool(stops))
        self.update()

    def paintEvent(self, _event):
        if not self.stops:
            return
        p = QtGui.QPainter(self)
        bar = QtCore.QRectF(4, 2, self.width() - 8, 14)
        colours = [QtGui.QColor.fromRgbF(*[float(c) for c in rgb]) for _t, rgb in self.stops]
        n = len(colours)
        if self.blended and n > 1:
            run = QtGui.QLinearGradient(bar.topLeft(), bar.topRight())
            for i, c in enumerate(colours):
                run.setColorAt(i / (n - 1), c)
            p.fillRect(bar, run)
            for i, (text, _rgb) in enumerate(self.stops):
                x = bar.left() + bar.width() * i / (n - 1)
                where = Qt.AlignLeft if i == 0 else Qt.AlignRight if i == n - 1 else Qt.AlignHCenter
                left = x if i == 0 else x - 160 if i == n - 1 else x - 80
                p.drawText(QtCore.QRectF(left, 18, 160, 18), int(where | Qt.AlignVCenter), text)
        else:
            step = bar.width() / n
            for i, (text, _rgb) in enumerate(self.stops):
                p.fillRect(QtCore.QRectF(bar.left() + i * step, 2, step - 2, 14), colours[i])
                p.drawText(QtCore.QRectF(bar.left() + i * step, 18, step - 2, 18), int(Qt.AlignHCenter | Qt.AlignVCenter), text)
        p.end()


class BodyDialog(QtWidgets.QDialog):
    """Subclasses give NAME, TITLE, HEAD and SOLIDS, and define settings(form), analyse(target) and what they need of
    rows(result), summary(result), paint(target, result), read(target, element, point)."""

    NAME, TITLE, HEAD, SOLIDS = "NXBodyDialog", "Analysis", (), True
    SIZE = (560, 640)

    def __init__(self, document, target=None, parent=None):
        super().__init__(parent)
        self.setObjectName(self.NAME)
        self.setWindowTitle(self.TITLE)
        self.resize(*self.SIZE)
        self.document = document
        self.target = None
        self.result = None
        self.overlay = None
        self.took = 0.0
        self._seen = None
        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.pick = QtWidgets.QPushButton("Select Body", self)
        self.pick.setObjectName("nxAnalysisPick")
        self.pick.setCheckable(True)
        self.pick.setAutoDefault(False)
        self.pick.toggled.connect(self._picking)
        top.addWidget(self.pick)
        self.name = QtWidgets.QLabel(self)
        self.name.setObjectName("nxAnalysisBody")
        top.addWidget(self.name, 1)
        lay.addLayout(top)
        self.form = QtWidgets.QFormLayout()
        lay.addLayout(self.form)
        self.settings(self.form)
        self.legend = Legend(self)
        lay.addWidget(self.legend)
        self.text = QtWidgets.QLabel(self)
        self.text.setObjectName("nxAnalysisSummary")
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.text)
        self.table = None
        if self.HEAD:
            self.table = QtWidgets.QTableWidget(0, len(self.HEAD), self)
            self.table.setObjectName("nxAnalysisTable")
            self.table.setHorizontalHeaderLabels(list(self.HEAD))
            self.table.verticalHeader().hide()
            self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.table.horizontalHeader().setStretchLastSection(True)
            self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)       # as given: worst first
            self.table.setSortingEnabled(True)
            self.table.itemSelectionChanged.connect(self._row_chosen)
            lay.addWidget(self.table, 1)
        self.filler = QtWidgets.QWidget(self)               # keeps the rest at the top without a table
        self.filler.setVisible(self.table is None)
        lay.addWidget(self.filler, 1)
        self.message = QtWidgets.QLabel(self)
        self.message.setObjectName("nxAnalysisMessage")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        row = QtWidgets.QHBoxLayout()
        self.buttons(row)
        row.addStretch(1)
        self.refresh = self.button(row, "Update", self.run)
        self.copy = self.button(row, "Copy Report", self.copy_report)
        self.button(row, "Close", self.close)
        lay.addLayout(row)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.run)
        self._look = QtCore.QTimer(self)
        self._look.setSingleShot(True)
        self._look.setInterval(0)
        self._look.timeout.connect(self._selected)
        self._point = None
        self._watch()
        self.finished.connect(lambda _r: self._leave())
        self.set_target(target)

    def show_table(self, on):
        self.table.setVisible(on)
        self.filler.setVisible(not on)

    # ---- what a subclass gives
    def settings(self, form):
        pass

    def buttons(self, row):
        pass

    def analyse(self, target):
        return None

    def rows(self, result):
        """[(cells, place)]: place is "Face3", "Edge5", a list of those, or None."""
        return []

    def summary(self, result):
        return ""

    def paint(self, target, result):
        pass

    def read(self, target, element, point):
        """A sentence on the place clicked in the model."""
        return ""

    # ---- the body
    def button(self, row, text, act):
        b = QtWidgets.QPushButton(text, self)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _on=False: act())
        row.addWidget(b)
        return b

    def set_target(self, target):
        self.target = target
        self.name.setText(target.label if target else "Select the body in the model or the tree")
        self.pick.setChecked(target is None)
        self.refresh.setEnabled(target is not None)
        self.copy.setEnabled(False)
        self.run()

    def _picking(self, on):
        if on:
            self.message.setText("")
            self._look.start()                              # what is selected already counts

    def later(self, *_):
        """A setting changed."""
        self._timer.start()

    def run(self):
        import time
        self._timer.stop()
        if self.target is None:
            self._blank()
            return
        now = self.target.again()
        if now is None:
            self.set_target(None)
            self.message.setText("The body is gone: select another.")
            return
        self.target = now
        self.name.setText(now.label)
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        start = time.perf_counter()
        try:
            self.result = self.analyse(now)
            self._show()
            self.message.setText("")
        except Exception as e:
            self._blank()
            self.message.setText(str(e) or type(e).__name__)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.took = time.perf_counter() - start

    def _blank(self):
        self.result = None
        self.text.setText("")
        self.legend.show_stops([])
        self.copy.setEnabled(False)
        if self.table is not None:
            self.table.setRowCount(0)
        if self.overlay is not None:
            self.overlay.clear()

    def _show(self):
        self.text.setText(self.summary(self.result))
        self.copy.setEnabled(True)
        if self.table is not None:
            self._fill(self.rows(self.result))
        overlay = self.drawing()
        if overlay is not None:
            overlay.clear()
            self.paint(self.target, self.result)

    def _fill(self, rows):
        t = self.table
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for r, (cells, place) in enumerate(rows):
            for c, value in enumerate(cells):
                item = value if isinstance(value, Cell) else Cell(value)
                item.setData(PLACE, place)
                t.setItem(r, c, item)
        t.setSortingEnabled(True)
        if t.columnCount() > 1:
            t.resizeColumnsToContents()
        t.blockSignals(False)

    def drawing(self):
        """The overlay in the graphics window, or None without one."""
        if self.overlay is None or self.overlay.root is None:
            try:
                from . import view_overlay
                self.overlay = view_overlay.Overlay(self.document)
            except Exception:
                self.overlay = None
        return self.overlay

    # ---- rows and the model
    def _row_chosen(self):
        if self.overlay is None or self.target is None:
            return
        edges = []
        for i in self.table.selectionModel().selectedRows():
            place = self.table.item(i.row(), 0).data(PLACE)
            for name in place if isinstance(place, (list, tuple)) else [place]:
                shape = self.shape_at(name) if name else None
                if shape is not None:
                    edges += shape.Edges or [shape]
        self.overlay.mark(edges)

    def shape_at(self, place):
        """What a row's place outlines in the model."""
        return self.target.element(place)

    def choose(self, place):
        """Select the row about a place."""
        if self.table is None:
            return
        for r in range(self.table.rowCount()):
            at_row = self.table.item(r, 0).data(PLACE)
            if at_row == place or (isinstance(at_row, (list, tuple)) and place in at_row):
                self.table.selectRow(r)
                return

    def _selected(self):
        """Something was selected in the model or the tree."""
        import FreeCADGui as Gui
        if self.pick.isChecked():
            for target in reversed(picked(self.SOLIDS)):
                if target.document == self.document and self.accept_target(target):
                    Gui.Selection.clearSelection()         # its highlight would hide the colours
                    self.set_target(target)
                    return
            if Gui.Selection.getSelectionEx("", 0):
                self.message.setText("That has no solid body." if self.SOLIDS else "That has no surface.")
            return
        if self.target is None:
            return
        for s in Gui.Selection.getSelectionEx("", 0):
            for i, sub in enumerate(s.SubElementNames):
                on = at(s.Object, sub)
                if on is None or on.key() != self.target.key():
                    continue
                name = sub.split(".")[-1]
                points = s.PickedPoints
                self.choose(name)
                self.message.setText(self.read(self.target, name, points[i] if i < len(points) else None))

    def accept_target(self, target):
        return True

    # ---- following the document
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
            import FreeCADGui as Gui
            Gui.Selection.addObserver(self._picks, 0)
            App.addDocumentObserver(self._changes)
        except Exception:
            self._picks = None

    def _changed(self):
        if self.target is None:
            return
        now = self.target.again()
        if now is not None and now.shape.hashCode() == self.target.shape.hashCode() and (
                now.shape.isSame(self.target.shape)):
            return
        if self.took > SLOW:
            self.message.setText("The part has changed: press Update.")
        else:
            self._timer.start()

    def _leave(self):
        if self._picks is not None:
            import FreeCADGui as Gui
            Gui.Selection.removeObserver(self._picks)
            App.removeDocumentObserver(self._changes)
            self._picks = None
        self._timer.stop()
        self._look.stop()
        if self.overlay is not None:
            self.overlay.close()
            self.overlay = None

    # ---- the report
    def report(self):
        """The result as Markdown."""
        out = [f"# {self.TITLE}: {self.target.label}", "", self.text.text()]
        if self.table is not None and self.table.rowCount():
            out += ["", "| " + " | ".join(self.HEAD) + " |", "|" + "---|" * len(self.HEAD)]
            for r in range(self.table.rowCount()):
                out.append("| " + " | ".join(self.table.item(r, c).text() for c in range(len(self.HEAD))) + " |")
        return "\n".join(out) + "\n"

    def copy_report(self):
        if self.result is not None:
            self.message.setText("The report is on the clipboard." if qt.copy_text(self.report())
                                 else "Another program is holding the clipboard: try again.")


def open_for(key, cls):
    """Open an analysis on the selected body, on the only one there is, or asking for one."""
    import FreeCADGui as Gui
    doc = App.ActiveDocument
    chosen = picked(cls.SOLIDS)
    if not chosen:
        only = bodies(doc, cls.SOLIDS)
        chosen = only if len(only) == 1 else []
    else:
        Gui.Selection.clearSelection()
    target = chosen[-1] if chosen else None
    old = modeless.current(key)
    if old is not None and getattr(old, "nx_document", None) == doc.Name:
        if target is not None:
            old.set_target(target)
        old.show()
        old.raise_()
        return old
    return modeless.show(key, lambda parent: cls(doc.Name, target, parent), doc.Name)


class Command:
    """A command that opens an analysis."""

    def __init__(self, dialog, menu, tip):
        self.dialog, self.menu, self.tip = dialog, menu, tip

    def GetResources(self):
        return {"MenuText": self.menu, "ToolTip": self.tip, "Pixmap": ""}

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        return open_for(self.dialog.NAME, self.dialog)
