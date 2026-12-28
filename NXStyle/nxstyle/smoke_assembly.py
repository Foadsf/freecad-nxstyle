# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the Assembly tools through their commands and dialogs (called from smoke.py; the host operations
themselves are tests/fc_assembly.py): the two navigators, Touch/Align on picked faces, Pattern Component, the WAVE
Geometry Linker, and an exploded view applied, restored and placed on a drawing."""

import FreeCAD as App
import FreeCADGui as Gui

from . import assembly_host as host
from . import feature_ui
from .qt import QtWidgets, dialog_button
from .ribbon import trigger
from .smoke_selection import qwait

OK = QtWidgets.QDialogButtonBox.Ok


def pick(doc, asm, *paths):
    Gui.Selection.clearSelection()
    for path in paths:
        Gui.Selection.addSelection(doc.Name, asm.Name, path)
    qwait(200)


def accept(panel):
    qwait(300)
    ok = dialog_button(OK, panel.form)
    if ok is None or not ok.isEnabled():
        return f"OK is disabled: {panel.error}"
    ok.click()
    return "OK"


def command(smoke, name, act, shot):
    """Open the command's dialog on the selection, call act(panel), and close it if act did not."""
    qwait(400)                                  # command states follow the selection on a timer
    trigger(name)
    qwait(300)
    panel = feature_ui.current()
    if panel is None:
        return {}
    try:
        if shot:
            smoke.shot(shot)
        return {"result": act(panel)}
    finally:
        if panel.open:
            panel.cancel()


def choose(panel, prop, value):
    panel.fields[prop].setCurrentIndex(panel.fields[prop].findData(value))
    panel._chosen()


def saved(panel, act):
    panel.type_list.setCurrentIndex(panel.type_list.findData("Saved Exploded View"))
    panel._type_chosen("Saved Exploded View")
    choose(panel, "Act", act)
    return accept(panel)


def build(doc):
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    plate_src = doc.addObject("Part::Box", "PlateSrc")
    plate_src.Length, plate_src.Width, plate_src.Height = 40, 40, 5
    pin_src = doc.addObject("Part::Cylinder", "PinSrc")
    pin_src.Radius, pin_src.Height = 4, 20
    block_src = doc.addObject("Part::Box", "BlockSrc")
    block_src.Length = block_src.Width = block_src.Height = 10
    doc.recompute()
    parts = []
    for name, src, at in (("Plate", plate_src, (0, 0, 0)), ("Pin", pin_src, (60, 10, 0)),
                          ("Block", block_src, (15, 15, 30))):
        link = doc.addObject("App::Link", name)
        link.LinkedObject = src
        link.Label = name
        link.Placement.Base = App.Vector(*at)
        asm.addObject(link)
        src.ViewObject.Visibility = False
        parts.append(link)
    doc.recompute()
    return asm, parts


def run(smoke):
    before = App.ActiveDocument
    doc = App.newDocument("SmokeAssemblyUi")
    doc.UndoMode = 1
    try:
        asm, (plate, pin, block) = build(doc)
        qwait(300)
        view = Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")[0]
        view.viewAxonometric()
        view.fitAll()
        qwait(500)
        host.fix_component(doc, asm, plate)

        trigger("NXStyle_AssemblyNavigator")
        qwait(900)
        nav = smoke.shell.assembly_navigator
        rows = [nav.comp_tree.topLevelItem(i).text(0) for i in range(nav.comp_tree.topLevelItemCount())]
        smoke.check("Assembly Navigator: the command shows the dock with the three components",
                    nav.isVisible() and not nav.visibleRegion().isEmpty() and rows == ["Plate", "Pin", "Block"],
                    f"visible {nav.isVisible()}, rows {rows}, status {nav.status.text()!r}")

        pick(doc, asm, "Plate.Face6", "Block.Face5")
        got = command(smoke, "NXStyle_TouchAlign",
                      lambda d: (len(d.picks["pair"]), accept(d)), "asm_touch_dialog.png")
        qwait(900)
        status = [(nav.constraint_tree.topLevelItem(i).text(1), nav.constraint_tree.topLevelItem(i).text(2))
                  for i in range(nav.constraint_tree.topLevelItemCount())]
        smoke.check("Touch/Align on two picked faces: the dialog takes both, OK seats the block on the plate and "
                    "the Constraint Navigator shows it satisfied",
                    got.get("result") == (2, "OK") and abs(block.Placement.Base.z - 5) < 1e-6
                    and len(status) == 2 and all("atisf" in s for _n, s in status),
                    f"{got}, block z {block.Placement.Base.z}, constraints {status}")
        smoke.shot("asm_navigator.png")

        nav.comp_tree.setCurrentItem(nav.comp_tree.topLevelItem(1))
        actions = {a[0]: a for a in nav.component_actions()}
        actions["Make Work Part"][3]()
        qwait(500)
        work = getattr(asm, "NXWorkPart", "")
        nav.comp_tree.setCurrentItem(nav.comp_tree.topLevelItem(1))
        {a[0]: a for a in nav.component_actions()}["Suppress"][3]()
        qwait(500)
        suppressed = bool(pin.Suppressed)
        marks = nav.comp_tree.topLevelItem(1).text(3)
        nav.comp_tree.setCurrentItem(nav.comp_tree.topLevelItem(1))
        {a[0]: a for a in nav.component_actions()}["Unsuppress"][3]()
        qwait(500)
        smoke.check("Navigator menu: Make Work Part, Suppress and Unsuppress act on the component",
                    work == "Pin" and suppressed and "suppressed" in marks and not pin.Suppressed,
                    f"work {work!r}, suppressed {suppressed}, marks {marks!r}, after {pin.Suppressed}")

        pick(doc, asm, "Pin.")
        def pattern(d):
            d.fields["Count"].setValue(3)
            d.fields["Pitch"].set_value_mm(12)
            choose(d, "Along", "X")
            return accept(d)
        got = command(smoke, "NXStyle_PatternComponent", pattern, "asm_pattern_dialog.png")
        qwait(700)
        smoke.check("Pattern Component: count 3, pitch 12 makes three pins",
                    got.get("result") == "OK" and int(getattr(pin, "ElementCount", 0)) == 3
                    and abs(pin.Shape.BoundBox.XLength - 32) < 0.05,
                    f"{got}, count {getattr(pin, 'ElementCount', None)}, pins span {pin.Shape.BoundBox.XLength}")

        names = {o.Name for o in doc.Objects}
        pick(doc, asm, "Block.Face6")
        got = command(smoke, "NXStyle_WaveLinker",
                      accept, "asm_wave_dialog.png")
        qwait(700)
        made = [o for o in doc.Objects if o.Name not in names and "Binder" in o.TypeId]
        links = host.wave_links(doc)
        smoke.check("WAVE Geometry Linker: a picked face is linked as a face",
                    got.get("result") == "OK" and len(made) == 1 and len(links) == 1
                    and len(made[0].Shape.Faces) == 1 and abs(made[0].Shape.Area - 100) < 1e-6,
                    f"{got}, made {[o.Name for o in made]}, links {links}")
        pick(doc, asm)
        got = command(smoke, "NXStyle_WaveLinker", lambda d: d.fields["Link"].itemText(0), "asm_wave_list.png")
        smoke.check("WAVE Geometry Linker lists the link of this part", "Block" in str(got.get("result")), got)

        # where the shapes are: a link array keeps its own Placement at the origin
        centre = lambda c: c.Shape.BoundBox.Center                                  # noqa: E731
        home = {c.Name: centre(c) for c in (pin, block)}
        pick(doc, asm, "Block.", "Pin.")

        def explode(d):
            choose(d, "Way", "")
            d.fields["Distance"].set_value_mm(30)
            return accept(d)
        got = command(smoke, "NXStyle_ExplodedView", explode, "asm_explode_dialog.png")
        qwait(700)
        view.fitAll()
        qwait(400)
        smoke.shot("asm_exploded.png")
        moved = {c.Name: round((centre(c) - home[c.Name]).Length, 1) for c in (pin, block)}
        views = host.exploded_views(asm)
        smoke.check("Exploded View: the picked components move by up to the distance, saved in the assembly",
                    got.get("result") == "OK" and len(views) == 1 and max(moved.values()) == 30
                    and min(moved.values()) > 0, f"{got}, moved {moved}, views {[v.Label for v in views]}")

        pick(doc, asm)
        got = command(smoke, "NXStyle_ExplodedView",
                      lambda d: (d.kind, accept(d)), "asm_explode_saved.png")
        qwait(700)
        back = {c.Name: round((centre(c) - home[c.Name]).Length, 1) for c in (pin, block)}
        smoke.check("Exploded View, Restore Assembly: components are back",
                    got.get("result") == ("Saved Exploded View", "OK") and max(back.values()) == 0, f"{got}, off by {back}")

        got = command(smoke, "NXStyle_ExplodedView",
                      lambda d: saved(d, "drawing"), None)
        qwait(1500)
        pages = [o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawPage")]
        drawn = [v for p in pages for v in p.Views if v.isDerivedFrom("TechDraw::DrawViewPart")]
        edges = 0
        if drawn:
            pages[0].ViewObject.doubleClicked()
            for _ in range(50):
                qwait(100)
                edges = len(drawn[0].getVisibleEdges())
                if edges:
                    break
        qwait(800)
        smoke.shot("asm_exploded_drawing.png")
        smoke.check("Exploded View, Place on Drawing: a sheet with a view that has edges",
                    len(pages) == 1 and len(drawn) == 1 and edges > 0,
                    f"{got}, pages {len(pages)}, views {len(drawn)}, visible edges {edges}")
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)
