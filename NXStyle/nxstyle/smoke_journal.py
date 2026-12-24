# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of NX journals in the window, called from smoke.py: Play, Record and Stop Recording through their
commands (file dialogs answered by the test), the listing window's text, a journal that fails, a PDF of a sheet
(FreeCAD draws one only with its window), and the recorded journal played back on a second part."""

import os
import tempfile

import FreeCAD as App
import FreeCADGui as Gui

PLAYED = """import os
import sys
import NXOpen
import NXOpen.Drawings
s = NXOpen.Session.GetSession()
here = os.path.dirname(os.path.abspath(__file__))
f = s.Parts.FileNew()
f.TemplateFileName = "model-plain-1-mm-template.prt"
f.Units = NXOpen.Part.Units.Millimeters
f.NewFileName = os.path.join(here, "smoke_journal.prt")
f.MakeDisplayedPart = True
f.Commit()
f.Destroy()
p = s.Parts.Work
b = p.Features.CreateBlockFeatureBuilder(None)
b.SetOriginAndLengths(NXOpen.Point3d(0.0, 0.0, 0.0), "80", "40", "20")
b.CommitFeature()
b.Destroy()
k = NXOpen.Drawings.DrawingSheet
sheet = p.DrawingSheets.InsertSheet("SHT1", k.StandardSheetSize.A3, 1.0, 1.0, k.ProjectionAngleType.FirstAngle)
v = p.DraftingViews.CreateStandardViewsBuilder()
v.Commit()
v.Destroy()
pdf = p.PlotManager.CreatePrintPdfbuilder()
pdf.SourceBuilder.SetSheets([sheet])
pdf.Filename = os.path.join(here, "sheet.pdf")
pdf.Commit()
pdf.Destroy()
w = s.ListingWindow
w.Open()
w.WriteLine("hello from the journal")
"""
FAILING = """import NXOpen
work = NXOpen.Session.GetSession().Parts.Work
work.Features.CreateNoSuchBuilder(None)
"""


def run(smoke):
    from . import commands, journal_ui
    from .qt import QtWidgets
    box, files = QtWidgets.QMessageBox, QtWidgets.QFileDialog
    kept = commands.show_information, box.warning, files.getOpenFileName, files.getSaveFileName
    before = set(App.listDocuments())
    shown, warned, answer = [], [], {}
    folder = tempfile.mkdtemp(prefix="nxjournal")

    def write(name, text):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    commands.show_information = lambda text, *a, **k: shown.append(text)
    box.warning = staticmethod(lambda *a, **k: warned.append(a[2]))
    files.getOpenFileName = staticmethod(lambda *a, **k: (answer["open"], ""))
    files.getSaveFileName = staticmethod(lambda *a, **k: (answer["save"], ""))
    try:
        answer["open"] = write("played.py", PLAYED)
        Gui.runCommand("NXStyle_PlayJournal")
        doc = App.ActiveDocument
        bodies = [o for o in doc.Objects if o.TypeId == "PartDesign::Body"] if doc else []
        smoke.check("Play Journal: an NXOpen journal makes a part with a body of 80 x 40 x 20",
                    len(bodies) == 1 and abs(bodies[0].Shape.Volume - 64000) < 1e-6 and not warned,
                    {"document": doc and doc.Name, "warnings": warned})
        smoke.check("Play Journal: the listing window's lines are shown",
                    bool(shown) and shown[0].startswith("hello from the journal"), shown[:1])
        pdf = os.path.join(folder, "sheet.pdf")
        smoke.check("Play Journal: a drawing sheet is printed to PDF",
                    os.path.isfile(pdf) and open(pdf, "rb").read(5) == b"%PDF-", os.listdir(folder))
        answer["open"] = write("failing.py", FAILING)
        Gui.runCommand("NXStyle_PlayJournal")
        smoke.check("Play Journal: a journal that fails says at which line, and what is missing",
                    len(warned) == 1 and "line 3" in warned[0] and "CreateNoSuchBuilder" in warned[0], warned)
        if not bodies:
            return
        stop, record = Gui.Command.get("NXStyle_StopJournal"), Gui.Command.get("NXStyle_RecordJournal")
        idle = stop.isActive()
        answer["save"] = os.path.join(folder, "recorded")
        Gui.runCommand("NXStyle_RecordJournal")
        smoke.check("Record Journal: Stop Recording can be used only while recording",
                    not idle and stop.isActive() and not record.isActive())
        rod = doc.addObject("PartDesign::AdditiveCylinder", "Rod")
        bodies[0].addObject(rod)
        rod.Radius, rod.Height = 5, 60
        doc.recompute()
        made = bodies[0].Shape.Volume
        Gui.runCommand("NXStyle_StopJournal")
        path = answer["save"] + ".py"
        text = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
        smoke.check("Record Journal: the feature made while recording is written, the older one is not",
                    "CreateCylinderBuilder" in text and "CreateBlockFeatureBuilder" not in text, shown[-1:])
        doc.undoMode = 0
        bodies[0].removeObject(rod)
        doc.removeObject(rod.Name)
        doc.recompute()
        without = bodies[0].Shape.Volume
        answer["open"] = path
        Gui.runCommand("NXStyle_PlayJournal")
        smoke.check("Record Journal: played back, it makes the same body again",
                    abs(without - 64000) < 1e-6 and abs(bodies[0].Shape.Volume - made) < 1e-6 and len(warned) == 1,
                    {"recorded": made, "without": without, "played": bodies[0].Shape.Volume, "warnings": warned[1:]})
    finally:
        commands.show_information, box.warning, files.getOpenFileName, files.getSaveFileName = kept
        journal_ui.recording.update(part=None, path="", before=set())
        for name in set(App.listDocuments()) - before:
            App.closeDocument(name)