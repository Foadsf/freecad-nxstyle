# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the sketcher additions in a real sketch (called from smoke.py; the sketch operations themselves are
tests/fc_sketcher.py): the labelled dynamic dimensions and Tab while the Line tool runs, Rapid Dimension on a picked
line (the NX key D), Relations Browser, Pattern Curve and Inference Settings through their dialogs."""

import FreeCAD as App
import FreeCADGui as Gui

from . import sketch_parity_ui as ui, sketch_ui
from .qt import Qt, QtCore, QtWidgets
from .ribbon import CommandButton, trigger
from .smoke_selection import qwait
from .tutorial import qtest, settle_view


def button_click(smoke, label):
    r = smoke.shell.ribbon
    for i in range(r.stack.count()):
        found = next((b for b in r.stack.widget(i).findChildren(CommandButton) if b.nx_label == label), None)
        if found is not None:
            r.select(r.tabs.tabText(i))
            qwait(500)
            if not found.isEnabled():
                return False
            (found.defaultAction() or found).trigger() if found.defaultAction() else found.click()
            qwait(400)
            return True
    return False


def run(smoke):
    before = App.ActiveDocument
    doc = App.newDocument("SmokeSketchUi")
    doc.UndoMode = 1
    try:
        sk = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        Gui.ActiveDocument.setEdit(sk.Name)
        qwait(1500)
        view = Gui.ActiveDocument.ActiveView
        view.viewTop()
        view.fitAll()
        settle_view(view)
        dynamic(smoke, sk)
        rapid(smoke, sk)
        relations_and_patterns(smoke, sk)
    finally:
        for name in ("dialog", "relations_dock"):
            widget = ui._open.get(name)
            if widget is not None:
                widget.close()
        Gui.Selection.clearSelection()
        if Gui.getDocument(doc.Name).getInEdit() is not None:
            Gui.getDocument(doc.Name).resetEdit()
        qwait(500)
        App.closeDocument(doc.Name)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)


def dynamic(smoke, sk):
    f = smoke.nav()
    w = f.widget
    app = QtWidgets.QApplication.instance()
    mw = Gui.getMainWindow()

    def move(x, y):
        smoke.send(f, QtCore.QEvent.MouseMove, QtCore.QPoint(x, y), Qt.NoButton, Qt.NoButton)
        qwait(200)

    def click(x, y):
        p = QtCore.QPoint(x, y)
        smoke.send(f, QtCore.QEvent.MouseButtonPress, p, Qt.LeftButton, Qt.LeftButton)
        smoke.send(f, QtCore.QEvent.MouseButtonRelease, p, Qt.LeftButton, Qt.NoButton)
        qwait(300)

    ran = button_click(smoke, "Line")
    if app.activeWindow() is None and hasattr(app, "setActiveWindow"):
        app.setActiveWindow(mw)
    w.setFocus()
    cx, cy = w.width() // 2, w.height() // 2
    move(cx - 150, cy)
    click(cx - 150, cy)
    move(cx + 80, cy - 60)
    qwait(600)                                  # the labels follow on a 250 ms timer
    fields = sketch_ui.on_view_fields(w)
    labels = [x.property("nxDynamicLabel") for x in fields]
    smoke.shot("sketch_dynamic_labels.png")
    smoke.check("Line from the ribbon: the fields beside the pointer are labelled as NX's dynamic dimensions",
                ran and len(fields) >= 2 and all(labels),
                f"ran {ran}, tool {ui.guard.tool if ui.guard else None}, {len(fields)} fields, labels {labels}")
    order = []
    if fields:
        w.setFocus()
        for _ in range(3):
            target = app.focusWidget() or w
            qtest().keyClick(target, Qt.Key_Tab)
            qwait(200)
            focus = app.focusWidget()
            order.append(next((i for i, x in enumerate(sketch_ui.on_view_fields(w))
                               if focus is x or focus is x.lineEdit()), None))
    smoke.check("Tab cycles the dynamic dimension fields", len(fields) == 2 and order[:2] != [None, None]
                and None not in order and order[0] != order[1] and order[2] == order[0], f"focus order {order}")
    qtest().keyClick(app.focusWidget() or w, Qt.Key_Escape)
    qwait(300)
    qtest().keyClick(w, Qt.Key_Escape)
    qwait(300)
    if sketch_ui.edited_sketch() is None:       # a third Esc would leave the sketch
        Gui.ActiveDocument.setEdit(sk.Name)
        qwait(1000)


def rapid(smoke, sk):
    import Part
    Gui.Selection.clearSelection()
    while sk.GeometryCount:
        sk.delGeometry(0)
    sk.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(30, 0, 0)), False)
    sk.Document.recompute()
    Gui.Selection.addSelection(sk, "Edge1")
    qwait(600)
    app = QtWidgets.QApplication.instance()
    f = smoke.nav()
    if app.activeWindow() is None and hasattr(app, "setActiveWindow"):
        app.setActiveWindow(Gui.getMainWindow())
    f.widget.setFocus()
    qtest().keyClick(f.widget, Qt.Key_D)
    qwait(800)
    dialog = ui._open.get("dialog")
    shown = dialog is not None and dialog.isVisible()
    if shown:
        smoke.shot("sketch_rapid_dimension.png", dialog)
        dialog.accept()
        qwait(500)
    kinds = [c.Type for c in sk.Constraints]
    smoke.check("D on a picked line: the dimension dialog, OK keeps a length of 30",
                shown and kinds == ["Distance"] and abs(sk.Constraints[0].Value - 30) < 1e-6,
                f"dialog {shown}, constraints {[(c.Type, c.Value) for c in sk.Constraints]}")


def relations_and_patterns(smoke, sk):
    Gui.Selection.clearSelection()
    trigger("NXStyle_RelationsBrowser")
    qwait(800)
    widget = ui._open.get("relations")
    dock = ui._open.get("relations_dock")
    rows = len(widget.visible_rows()) if widget is not None else 0
    smoke.shot("sketch_relations.png")
    smoke.check("Relations Browser lists the sketch's relations",
                dock is not None and dock.isVisible() and rows == len(sk.Constraints) > 0, f"rows {rows}")
    if dock is not None:
        dock.close()

    Gui.Selection.addSelection(sk, "Edge1")
    qwait(500)
    n = sk.GeometryCount
    trigger("NXStyle_PatternCurve")
    qwait(800)
    dialog = ui._open.get("dialog")
    shown = dialog is not None and dialog.isVisible()
    if shown:
        smoke.shot("sketch_pattern_curve.png", dialog)
        dialog.accept()
        qwait(600)
    smoke.check("Pattern Curve on a picked line makes copies", shown and sk.GeometryCount > n,
                f"dialog {shown}, curves {n} -> {sk.GeometryCount}")
    Gui.Selection.clearSelection()
    trigger("NXStyle_InferenceSettings")
    qwait(600)
    dialog = ui._open.get("dialog")
    shown = dialog is not None and dialog.isVisible() and dialog.windowTitle() == "Inference Settings"
    if shown:
        smoke.shot("sketch_inference.png", dialog)
        dialog.reject()
    smoke.check("Inference Settings opens its dialog", shown, dialog.windowTitle() if dialog else None)
