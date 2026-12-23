# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the PMI tab's other buttons (called from smoke.py): every PMI command whose dialog smoke_pmi_notes
does not drive opens its dialog on a selected face, OK makes the PMI object; the display, view and STEP commands."""

import os

import FreeCAD as App
import FreeCADGui as Gui

from . import ap242, pmi_ui
from .qt import QtWidgets
from .ribbon import trigger
from .smoke_pmi_notes import build, faces, widget
from .smoke_primitives import ok, ribbon_click
from .smoke_selection import qwait


def panel_title():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")
    if not Gui.Control.activeDialog() or dock is None:
        return None
    return next((w.windowTitle() for w in dock.findChildren(QtWidgets.QWidget)
                 if w.windowTitle() and w.windowTitle() != dock.windowTitle() and w.isVisible()), "?")


def close_panel():
    if Gui.Control.activeDialog():
        Gui.Control.closeDialog()
    qwait(300)


def close_boxes():
    for _ in range(3):
        box = QtWidgets.QApplication.activeModalWidget()
        if box is not None:
            box.reject()
            qwait(200)


def run(smoke):
    before = App.ActiveDocument
    doc = App.newDocument("SmokePmiPanels")
    doc.UndoMode = 1
    try:
        part = build(doc)
        view = Gui.ActiveDocument.ActiveView
        view.viewAxonometric()
        view.fitAll()
        qwait(500)
        f = faces(part)
        shown, made = {}, {}
        for label, subs in (("Feature Control Frame", [f["shaft"]]), ("Datum Feature Symbol", [f["left"]]),
                            ("Datum Target", [f["left"]]), ("Surface Texture", [f["right"]]),
                            ("Weld", [f["left"]]), ("Edge Condition", [f["right"]]),
                            ("Angular", [f["left"], f["shaft"]]), ("Coordinate", [f["right"]]),
                            ("Rapid Dimension", [f["shaft"]])):
            close_panel()
            names = {o.Name for o in pmi_ui.all_pmi(doc)}
            Gui.Selection.clearSelection()
            for s in subs:
                Gui.Selection.addSelection(doc.Name, part.Name, s)
            qwait(200)
            if label == "Rapid Dimension":        # the sketch and drafting tabs have the same label
                trigger("NXStyle_PMIRapidDimension")
            else:
                ribbon_click(smoke, label)
            qwait(300)
            shown[label] = bool(Gui.Control.activeDialog())
            slug = label.lower().replace(" ", "_")
            smoke.shot(f"pmi_{slug}_panel.png")
            place = widget(QtWidgets.QCheckBox, "placeAtClick")
            if place is not None:
                place.setChecked(False)
            pressed = ok() if shown[label] else False
            qwait(300)
            close_boxes()
            doc.recompute()
            new = [o for o in pmi_ui.all_pmi(doc) if o.Name not in names]
            made[label] = (pressed, new[-1].Callout if new else None)
            close_panel()
        smoke.check("PMI tab: each button opens its dialog on the selected faces",
                    all(shown.values()), shown)
        bad = {k: v for k, v in made.items() if v[1] is None or v[1].startswith("error")}
        smoke.check("PMI tab: OK makes the PMI object with a readable callout", not bad,
                    {k: v for k, v in made.items()})
        view.fitAll()
        qwait(500)
        smoke.shot("pmi_all.png")

        opened = {}
        for label in ("Tolerancing", "Inspection Plan", "Display in Views", "STEP with PMI",
                      "Import STEP with PMI"):
            close_panel()
            Gui.Selection.clearSelection()
            found = pmi_ui.all_pmi(doc)
            if label == "Display in Views" and found:
                Gui.Selection.addSelection(doc.Name, found[0].Name)
            qwait(300)
            ribbon_click(smoke, label)
            qwait(700)
            slug = label.lower().replace(" ", "_")
            smoke.shot(f"pmi_{slug}.png")
            if label == "Inspection Plan":
                window = Gui.getMainWindow().findChild(QtWidgets.QDialog, "NXInformation")
                text = window.findChild(QtWidgets.QPlainTextEdit) if window else None
                opened[label] = bool(text and "datum" in text.toPlainText().lower())
                if window:
                    window.close()
            elif label == "STEP with PMI" and Gui.Control.activeDialog() and ap242.available():
                path = os.path.join(App.getTempPath(), "nx_smoke_panel.step")
                widget(QtWidgets.QLineEdit, "stepFile").setText(path)
                ok()
                qwait(1500)
                smoke.shot("pmi_step_report.png")
                opened[label] = os.path.isfile(path) and os.path.getsize(path) > 1000
            else:
                opened[label] = bool(Gui.Control.activeDialog())
            close_boxes()
            close_panel()
        smoke.check("PMI tab: Tolerancing, Inspection Plan, Display in Views, STEP export and import open and work",
                    all(opened.values()), opened)

        views = len([o for o in doc.Objects if "ModelView" in o.Name or "Camera" in o.PropertiesList])
        ribbon_click(smoke, "New Model View")
        qwait(700)
        close_boxes()
        close_panel()
        more = len([o for o in doc.Objects if "ModelView" in o.Name or "Camera" in o.PropertiesList])
        first = pmi_ui.all_pmi(doc)[0]
        first.ViewObject.Visibility = False
        ribbon_click(smoke, "Show All PMI")
        qwait(500)
        smoke.check("PMI tab: New Model View saves a view; Show All PMI shows a hidden annotation again",
                    more == views + 1 and first.ViewObject.Visibility,
                    f"views {views} -> {more}, visible {first.ViewObject.Visibility}")
    finally:
        Gui.Selection.clearSelection()
        close_panel()
        App.closeDocument(doc.Name)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)
