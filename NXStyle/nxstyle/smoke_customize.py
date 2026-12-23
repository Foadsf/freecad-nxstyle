# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of Customize and Clip Section through their dialogs (called from smoke.py): Quick Access add and remove,
a ribbon group hidden and shown, a role saved and applied, the dark theme and back, Reset All; and a section through a
box with a hole, its cap and curves, gone when the dialog closes."""

import FreeCAD as App
import FreeCADGui as Gui

from . import commands, theme
from .qt import Qt, QtWidgets
from .ribbon import trigger
from .smoke_selection import qwait


def press(widget, text):
    b = next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text() == text)
    b.click()
    qwait(300)


def qat_names(smoke):
    return [getattr(w, "command", None) or getattr(w, "name", None) for w in
            (smoke.shell.ribbon.qat.widgetForAction(a) for a in smoke.shell.ribbon.qat.actions())]


def customize(smoke):
    shell = smoke.shell
    trigger("NXStyle_Customize")
    qwait(900)
    dlg = getattr(shell, "_customize_dialog", None)
    smoke.check("Customize opens its dialog", dlg is not None and dlg.isVisible(), dlg)
    if dlg is None:
        return
    for i in range(dlg.tabs.count()):
        dlg.tabs.setCurrentIndex(i)
        qwait(200)
        smoke.shot(f"customize_{i}_{dlg.tabs.tabText(i).split()[0]}.png", dlg)

    dlg.show_tab("Quick Access")
    count = len(shell.ribbon.qat.actions())
    listed = dlg.qat_list.count()
    dlg.qat_search.setText("NXStyle_ClipSection")
    dlg.qat_available.setCurrentRow(0)
    press(dlg, "Add →")
    added = (dlg.qat_list.count(), len(shell.ribbon.qat.actions()))
    smoke.shot("customize_qat_added.png")
    press(dlg, "← Remove")
    removed = (dlg.qat_list.count(), len(shell.ribbon.qat.actions()))
    smoke.check("Customize, Quick Access: Add puts the command on the toolbar, Remove takes it off",
                added == (listed + 1, count + 1) and removed == (listed, count),
                f"before {(listed, count)}, added {added}, removed {removed}")

    dlg.show_tab("Ribbon")
    tree = dlg.ribbon_tree
    tab = next((tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                if tree.topLevelItem(i).text(0) == shell.ribbon.tabs.tabText(1)), None)
    names = [shell.ribbon.tabs.tabText(i) for i in range(shell.ribbon.tabs.count())]
    if tab is not None:
        title = tab.text(0)
        tab.setCheckState(0, Qt.Unchecked)
        qwait(600)
        hidden = [shell.ribbon.tabs.tabText(i) for i in range(shell.ribbon.tabs.count())]
        press(dlg, "Reset Ribbon")
        qwait(600)
        shown = [shell.ribbon.tabs.tabText(i) for i in range(shell.ribbon.tabs.count())]
    else:
        title, hidden, shown = None, [], []
    smoke.check("Customize, Ribbon: an unticked tab leaves the ribbon, Reset Ribbon brings it back",
                title is not None and title not in hidden and shown == names,
                f"tab {title}, before {names}, hidden {hidden}, reset {shown}")

    dlg.show_tab("Roles")
    roles = dlg.role_list.count()
    dlg.role_name.setText("Smoke role")
    press(dlg, "Save Current as Role")
    saved = dlg.role_list.count()
    press(dlg, "Apply Role")
    status = dlg.role_status.text()
    press(dlg, "Delete Role")
    smoke.check("Customize, Roles: the current layout is saved, applied and deleted",
                saved == roles + 1 and "applied" in status and dlg.role_list.count() == roles,
                f"{roles} roles, saved {saved}, {status!r}, after delete {dlg.role_list.count()}")

    dlg.show_tab("Theme")
    radios = {b.text(): b for b in dlg.tabs.currentWidget().findChildren(QtWidgets.QAbstractButton)}
    dark = next((b for t, b in radios.items() if t.lower().startswith("dark")), None)
    light = next((b for t, b in radios.items() if t.lower().startswith("light")), None)
    seen = []
    if dark is not None and light is not None:
        dark.click()
        qwait(1500)
        seen.append(theme.TOKENS["panel"])
        smoke.shot("customize_dark.png")
        light.click()
        qwait(1500)
        seen.append(theme.TOKENS["panel"])
    smoke.check("Customize, Theme: Dark recolours the shell and Light restores it",
                len(seen) == 2 and seen[0] != seen[1], f"buttons {list(radios)}, panel colours {seen}")

    press(dlg, "Reset All to Defaults")
    qwait(900)
    press(dlg, "Close")
    smoke.check("Customize: Reset All then Close leaves the shipped Quick Access",
                not dlg.isVisible() and len(shell.ribbon.qat.actions()) == count,
                f"{len(shell.ribbon.qat.actions())} of {count}")


def clip(smoke):
    import Part
    before = App.ActiveDocument
    doc = App.newDocument("SmokeClip")
    doc.UndoMode = 1
    try:
        part = doc.addObject("Part::Feature", "Block")
        part.Shape = Part.makeBox(40, 30, 20).cut(Part.makeCylinder(6, 20, App.Vector(20, 15, 0)))
        doc.recompute()
        view = Gui.ActiveDocument.ActiveView
        view.viewAxonometric()
        view.fitAll()
        qwait(600)
        trigger("NXStyle_ClipSection")
        qwait(700)
        dlg = commands._clip_dialog
        smoke.check("Clip Section opens its dialog", dlg is not None and dlg.isVisible(), dlg)
        if dlg is None:
            return
        dlg.source.setCurrentIndex(dlg.source.findData("XY"))
        dlg.offset.setValue(10)
        press(dlg, "Apply")
        qwait(700)
        cap = doc.getObject(commands.SECTION_OBJECTS[0])
        area = cap.Shape.Area if cap is not None else 0
        want = 40 * 30 - 3.141592653589793 * 36
        smoke.shot("clip_xy.png")
        smoke.shot("clip_dialog.png", dlg)
        smoke.check("Clip Section at XY + 10: the view is clipped and the cap is the cut face, hole left open",
                    view.hasClippingPlane() and abs(area - want) < 1e-3, f"cap area {area}, want {want}")
        # an offset changed and applied again moves the section
        dlg.offset.setValue(15)
        press(dlg, "Apply")
        qwait(500)
        z = doc.getObject(commands.SECTION_OBJECTS[0]).Shape.BoundBox.ZMin
        smoke.check("Clip Section: Apply again moves the cut", abs(z - 15) < 1e-6, f"cap at z {z}")
        Gui.Selection.clearSelection()
        dlg.source.setCurrentIndex(dlg.source.findData("face"))
        dlg.offset.setValue(-5)
        side = next(i for i, f in enumerate(part.Shape.Faces) if abs(f.CenterOfMass.x - 40) < 1e-6)
        Gui.Selection.addSelection(doc.Name, part.Name, f"Face{side + 1}")
        press(dlg, "Apply")
        qwait(500)
        x = doc.getObject(commands.SECTION_OBJECTS[0]).Shape.BoundBox
        smoke.shot("clip_face.png")
        smoke.check("Clip Section from the selected face, 5 mm inside", abs(x.XMin - 35) < 1e-6 and x.XLength < 1e-6,
                    f"cap x {x.XMin}..{x.XMax}; status {dlg.status.text()!r}")
        dlg.close()
        qwait(500)
        left = [n for n in commands.SECTION_OBJECTS if doc.getObject(n) is not None]
        smoke.check("Clip Section: closing the dialog removes the plane, cap and curves",
                    not view.hasClippingPlane() and not left, f"plane {view.hasClippingPlane()}, left {left}")
    finally:
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)


def run(smoke):
    customize(smoke)
    clip(smoke)
