# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the Drafting dimension and table commands on a real sheet (called from smoke.py; the geometry is
tests/fc_drafting.py): the ribbon's Rapid Dimension on a picked edge, a linear dimension, Drafting Preferences, the
section view button and a parts list with balloons for a two-part assembly."""

import FreeCAD as App
import FreeCADGui as Gui

from . import drafting_dim_ui, drafting_host
from .smoke_typed import report_text
from .qt import QtWidgets
from .ribbon import is_enabled, trigger
from .smoke_drafting import edges_ready, template
from .smoke_modal import answering, button
from .smoke_selection import qwait

OK = QtWidgets.QDialogButtonBox.Ok


def accept(dialog):
    ok = button(dialog, OK)
    if ok is None or not ok.isEnabled():
        return "OK is missing or disabled"
    ok.click()
    return "OK"


def command(smoke, name, shot, act=accept):
    qwait(500)
    return answering(smoke, lambda: trigger(name), act, shot)


def build(doc):
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    src = doc.addObject("Part::Box", "PlateSrc")
    src.Length, src.Width, src.Height = 60, 40, 8
    pin = doc.addObject("Part::Cylinder", "PinSrc")
    pin.Radius, pin.Height = 5, 30
    doc.recompute()
    parts = []
    for name, source, at in (("Plate", src, (0, 0, 0)), ("Pin", pin, (30, 20, 8))):
        link = doc.addObject("App::Link", name)
        link.LinkedObject = source
        link.Label = name
        link.Placement.Base = App.Vector(*at)
        asm.addObject(link)
        source.ViewObject.Visibility = False
        parts.append(link)
    page = doc.addObject("TechDraw::DrawPage", "Sheet")
    tmpl = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    tmpl.Template = template("ANSIB_Landscape.svg") or template("A3_Landscape_blank.svg")
    page.Template = tmpl
    front = doc.addObject("TechDraw::DrawViewPart", "Front")
    page.addView(front)
    front.Source = parts
    front.Direction, front.XDirection = App.Vector(0, -1, 0), App.Vector(1, 0, 0)
    front.ScaleType = "Custom"
    front.Scale = 2.0
    front.X, front.Y = 110.0, 90.0
    doc.recompute()
    return page, front


def dimensions(page):
    return [v for v in page.Views if v.isDerivedFrom("TechDraw::DrawViewDimension")]


def run(smoke):
    before = App.ActiveDocument
    doc = App.newDocument("SmokeDraftingDim")
    doc.UndoMode = 1
    try:
        page, front = build(doc)
        smoke.shell.switch_application("drafting")
        qwait(1500)
        page.ViewObject.doubleClicked()
        qwait(500)
        edges = edges_ready(front)
        qwait(500)
        horizontal = next((i for i, e in enumerate(edges) if e.BoundBox.YLength < 1e-6
                           and abs(e.BoundBox.XLength - 60) < 1e-6), None)
        smoke.check("Drafting sheet: the base view has the plate's 60 mm edge", horizontal is not None,
                    [(round(e.BoundBox.XLength, 2), round(e.BoundBox.YLength, 2)) for e in edges])

        def select_edge():
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(front, f"Edge{horizontal}")
            qwait(600)

        for command_name, label in (("NXStyle_DraftingRapidDimension", "Rapid Dimension"),
                                    ("NXStyle_LinearDimension", "Linear")):
            select_edge()
            count = len(dimensions(page))
            enabled = is_enabled(command_name)
            said = len(report_text())
            got = command(smoke, command_name, f"draft_{label.split()[0].lower()}_dialog.png")
            qwait(800)
            made = dimensions(page)
            value = drafting_host.dimension_value(made[-1]) if len(made) > count else None
            smoke.check(f"Drafting {label} on a picked edge: its dialog, OK places a 60 mm dimension",
                        enabled and got.get("result") == "OK" and value is not None and abs(value - 60) < 1e-6,
                        f"enabled {enabled}, {got}, value {value}, dimensions {count} -> {len(made)}, "
                        f"history {drafting_dim_ui.HISTORY[-1:]}, report {report_text()[said:][-800:]!r}")
        smoke.shot("draft_dimensions.png")

        Gui.Selection.clearSelection()
        got = command(smoke, "NXStyle_DraftingPreferences", "draft_preferences.png", lambda d: "seen")
        smoke.check("Drafting Preferences opens its dialog", got.get("result") == "seen", got)

        select_edge()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(front)
        qwait(600)
        enabled = is_enabled("TechDraw_SectionView")
        trigger("TechDraw_SectionView")
        qwait(1200)
        panel = Gui.Control.activeDialog()
        smoke.shot("draft_section_panel.png")
        sections = [o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawViewSection")]
        smoke.check("Section View on the selected view opens FreeCAD's section panel", enabled and bool(panel),
                    f"enabled {enabled}, panel {panel}, sections {[s.Name for s in sections]}")
        if panel:
            Gui.Control.closeDialog()
            qwait(500)

        Gui.Selection.clearSelection()
        got = command(smoke, "NXStyle_PartsList", "draft_parts_list_dialog.png")
        qwait(1500)
        table, sheet, balloons = drafting_host.parts_list_objects(page)
        cells = []
        if sheet is not None:
            cells = [[sheet.getContents(f"{c}{r}").lstrip("'") for c in "ABC"] for r in (1, 2, 3)]
        smoke.shot("draft_parts_list.png")
        smoke.check("Parts List: a table of the two components and a balloon for each",
                    got.get("result") == "OK" and table is not None and len(balloons) == 2
                    and sorted(b.Text for b in balloons) == ["1", "2"],
                    f"{got}, table {table is not None}, balloons {[b.Text for b in balloons]}, cells {cells}")
    finally:
        Gui.Selection.clearSelection()
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        App.closeDocument(doc.Name)
        smoke.shell.switch_application("modeling")
        qwait(1500)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)
