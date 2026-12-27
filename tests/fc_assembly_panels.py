# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mirror Assembly, Replace Component, Reference Sets, Arrangements and Show Degrees of Freedom in the real window:
opened with nothing selected, picked on the parts, previewed, committed as one undo step, cancelled without a trace.

    python launch_nx.py --run tests/fc_assembly_panels.py
"""

import os
import sys
import tempfile
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui
import Part
from pivy import coin
from PySide import QtCore, QtWidgets

V = App.Vector
failures = []
passed = 0
modal = []


def check(ok, what, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failures.append(what)
        print(f"FAIL {what}  -- {detail}", flush=True)


def close(a, b, tol=1e-4):
    return abs(a - b) <= tol * max(1.0, abs(b))


def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 20)
        if time.monotonic() >= end:
            return


def close_modal():
    w = QtWidgets.QApplication.activeModalWidget()
    if w is not None:
        modal.append(w.windowTitle() or type(w).__name__)
        w.close()


def drawn(node, doc):
    act = coin.SoGetBoundingBoxAction(
        Gui.getDocument(doc.Name).ActiveView.getViewer().getSoRenderManager().getViewportRegion())
    act.apply(node)
    box = act.getBoundingBox()
    return None if box.isEmpty() else (*box.getMin().getValue(), *box.getMax().getValue())


def build():
    from nxstyle import assembly_host as host
    doc = App.newDocument("Panels")
    doc.UndoMode = 1
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    sources = {}
    for name, shape in (("PlateSrc", Part.makeBox(40, 40, 5).cut(Part.makeCylinder(4, 5, V(28, 12, 0)))),
                        ("PinSrc", Part.makeCylinder(4, 20)), ("LongSrc", Part.makeCylinder(4, 50))):
        sources[name] = doc.addObject("Part::Feature", name)
        sources[name].Shape = shape
        sources[name].ViewObject.Visibility = False
    parts = {}
    for name, src, at in (("Plate", "PlateSrc", (0, 0, 0)), ("Pin", "PinSrc", (60, 0, 3)), ("Pin2", "PinSrc", (80, 0, 3))):
        c = asm.newObject("App::Link", name)
        c.LinkedObject, c.Label = sources[src], name
        c.Placement.Base = V(*at)
        parts[name] = c
    doc.recompute()
    host.fix_component(doc, asm, parts["Plate"])
    wall = next(f"Face{i}" for i, f in enumerate(sources["PlateSrc"].Shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder")
    side = next(f"Face{i}" for i, f in enumerate(sources["PinSrc"].Shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder")
    host.apply_fit(doc, asm, parts["Pin"], side, parts["Plate"], wall)
    doc.clearUndos()
    pump()
    return doc, asm, parts, sources


def started(command):
    from nxstyle import feature_ui
    Gui.Selection.clearSelection()
    modal.clear()
    Gui.runCommand(command)
    pump()
    panel = feature_ui.current()
    check(panel is not None and not modal, f"{command[8:]} opens with nothing selected", modal)
    return panel


def choose(panel, prop, value):
    box = panel.fields[prop]
    box.setCurrentIndex(box.findData(value))
    panel._chosen()


def finish(panel):
    from nxstyle.qt import dialog_button
    b = dialog_button(QtWidgets.QDialogButtonBox.Ok, panel.form)
    if b.isEnabled():
        b.click()
    pump()
    return b


def mirror():
    doc, asm, parts, _src = build()
    count = len(asm.Group)
    panel = started("NXStyle_MirrorAssembly")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Pin.Face1")
    pump()
    check([p.leaf.Name for p in panel.picks["components"]] == ["Pin"], "a click on a face takes the whole component",
          (panel.picks, panel.refused))
    left = next(f"Face{i}" for i, f in enumerate(parts["Plate"].LinkedObject.Shape.Faces, 1)
                if f.CenterOfMass.x < 1e-6)
    panel.activate("plane")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Plate." + left)
    pump()
    made = [o for o in asm.Group if o.Label.endswith("(mirrored)")]
    check(panel.error is None and len(made) == 1 and close(made[0].Placement.Base.x, -28)
          and drawn(made[0].ViewObject.RootNode, doc) is not None, "the mirrored pin is previewed in the assembly",
          (panel.error, panel.picks, [o.Placement for o in made]))
    panel.type_list.setCurrentIndex(1)
    panel._type_chosen("Associative Mirror")
    pump()
    other = [o for o in asm.Group if o.Label.endswith("(opposite hand)")]
    check(panel.error is None and len(other) == 1 and len(asm.Group) == count + 1
          and close(other[0].Shape.BoundBox.Center.x, -28, 1e-2) and drawn(other[0].ViewObject.RootNode, doc) is not None,
          "another type replaces the preview", (panel.error, len(asm.Group) - count, other and (
              other[0].Shape.BoundBox, other[0].Placement, drawn(other[0].ViewObject.RootNode, doc),
              other[0].ViewObject.Visibility, other[0].Source, other[0].Plane)))
    panel.type_list.setCurrentIndex(0)
    panel._type_chosen("Reuse and Reposition")
    choose(panel, "Plane", "Y")
    made = [o for o in asm.Group if o.Label.endswith("(mirrored)")]
    check(panel.error is None and len(made) == 1 and close(made[0].Placement.Base.y, -12),
          "a plane of the assembly instead of a face", (panel.error, [o.Placement for o in made]))
    finish(panel)
    check(len(asm.Group) == count + 1 and len(doc.UndoNames) == 1, "OK: one component, one undo step",
          (len(asm.Group) - count, doc.UndoNames))
    doc.undo()
    doc.recompute()
    check(len(asm.Group) == count, "undone")
    panel = started("NXStyle_MirrorAssembly")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Pin.Face1")
    choose(panel, "Plane", "Z")
    panel.cancel()
    pump()
    check(len(asm.Group) == count and not doc.UndoNames, "Cancel leaves nothing", (len(asm.Group) - count, doc.UndoNames))


def replace():
    doc, asm, parts, src = build()
    panel = started("NXStyle_ReplaceComponent")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Pin.Face1")
    pump()
    check(panel.error is not None and "replacement" in panel.error, "it asks for the replacement", panel.error)
    choose(panel, "Part", f"{doc.Name}#LongSrc")
    check(panel.error is None and parts["Pin"].LinkedObject is src["LongSrc"] and close(
        parts["Pin"].Placement.Base.x, 28) and parts["Pin2"].LinkedObject is src["PinSrc"], "previewed in its place",
          (panel.error, parts["Pin"].Placement))
    panel.fields["All"].setChecked(True)
    pump()
    check(parts["Pin2"].LinkedObject is src["LongSrc"], "Replace All Occurrences takes the other pin along")
    panel.fields["All"].setChecked(False)
    pump()
    check(parts["Pin2"].LinkedObject is src["PinSrc"], "and gives it back")
    finish(panel)
    check(parts["Pin"].LinkedObject is src["LongSrc"] and len(doc.UndoNames) == 1, "OK", doc.UndoNames)
    doc.undo()
    doc.recompute()
    check(parts["Pin"].LinkedObject is src["PinSrc"], "undone")
    # a part from a file
    folder = tempfile.mkdtemp()
    other = App.newDocument("Bought")
    b = other.addObject("Part::Feature", "Bought")
    b.Shape = Part.makeCylinder(4, 33)
    other.recompute()
    path = os.path.join(folder, "bought.FCStd")
    other.saveAs(path)
    App.closeDocument(other.Name)
    App.setActiveDocument(doc.Name)
    doc.saveAs(os.path.join(folder, "asm.FCStd"))
    panel = started("NXStyle_ReplaceComponent")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Pin2.Face1")
    pump()
    panel.add_file(path)
    pump()
    check(panel.error is None and close(parts["Pin2"].Shape.BoundBox.ZLength, 33), "a part out of a file",
          (panel.error, parts["Pin2"].Shape.BoundBox))
    panel.cancel()
    pump()


def sets():
    doc, asm, parts, _src = build()
    body = doc.addObject("PartDesign::Body", "Bracket")
    box = body.newObject("PartDesign::AdditiveBox", "Block")
    plane = body.newObject("PartDesign::Plane", "Datum")
    doc.recompute()
    c = asm.newObject("App::Link", "Comp")
    c.LinkedObject = body
    doc.recompute()
    doc.clearUndos()
    plane.ViewObject.Visibility = True
    panel = started("NXStyle_ReferenceSets")
    Gui.Selection.addSelection(doc.Name, asm.Name, "Comp.Block.Face1")
    pump()
    check([p.leaf.Name for p in panel.picks["components"]] == ["Comp"], "Reference Sets takes the component",
          (panel.picks, panel.refused))
    choose(panel, "Set", "Model")
    check(panel.error is None and not plane.Visibility and box.Visibility, "Model is previewed",
          (panel.error, plane.Visibility, box.Visibility))
    choose(panel, "Set", "Empty")
    check(plane.Visibility and not c.Visibility, "Empty instead: the last preview is taken back",
          (plane.Visibility, c.Visibility))
    finish(panel)
    check(not c.ViewObject.Visibility and c.NXReferenceSet == "Empty", "OK hides the component")
    from nxstyle import shell
    nav = shell.instance().assembly_navigator if shell.instance() is not None else None
    if nav is not None:
        nav.refresh()
        check("set: Empty" in nav._comp_items["Comp"].text(3), "the navigator names the set", nav._comp_items["Comp"].text(3))
        nav.comp_tree.setCurrentItem(nav._comp_items["Pin"])
        actions = {a[0]: a[3] for a in nav.component_actions()}
        actions["Replace Component…"]()
        pump()
        from nxstyle import feature_ui
        panel = feature_ui.current()
        check(panel is not None and [p.leaf.Name for p in panel.picks["components"]] == ["Pin"],
              "Replace Component from the navigator has the component", panel and panel.picks)
        if panel is not None:
            panel.cancel()
            pump()


def freedom():
    from nxstyle import assembly_ops_ui as ui, assembly_host as host
    doc, asm, parts, _src = build()
    Gui.runCommand("NXStyle_ShowAssemblyDOF")
    pump()
    shown = ui._shown.get(doc.Name)
    box = shown and drawn(shown.node, doc)
    check(shown is not None and shown.result["total"] == 8 and box is not None, "the free motions are drawn",
          (shown and shown.result, box))
    host.fix_component(doc, asm, parts["Pin2"])
    pump(0.5)
    check(shown.result["total"] == 2 and drawn(shown.node, doc) != box, "and follow a new constraint",
          shown.result)
    Gui.runCommand("NXStyle_ShowAssemblyDOF")
    pump()
    check(doc.Name not in ui._shown, "the same command hides them")
    ui.toggle_freedom(doc)
    App.closeDocument(doc.Name)
    pump(0.5)
    check(not ui._shown, "closing the document ends them")


def arrangements():
    from nxstyle import modeless
    doc, asm, parts, _src = build()
    Gui.runCommand("NXStyle_Arrangements")
    pump()
    dlg = modeless.current("arrangements")
    check(dlg is not None and dlg.isVisible() and not dlg.isModal() and not modal, "Arrangements stays open beside the work")
    dlg.run("new")
    pump()
    parts["Pin2"].Placement.Base = V(80, 50, 3)
    doc.recompute()
    dlg.list.setCurrentItem(next(dlg.list.topLevelItem(i) for i in range(2) if dlg.list.topLevelItem(i).text(0) == "Default"))
    dlg.buttons["activate"].click()
    pump()
    check(close(parts["Pin2"].Placement.Base.y, 0), "Default puts it back", parts["Pin2"].Placement)
    doc.undo()
    pump(0.6)
    check(close(parts["Pin2"].Placement.Base.y, 50) and dlg.seen[1] != "Default", "undo, and the list follows",
          (parts["Pin2"].Placement, dlg.seen))
    App.closeDocument(doc.Name)
    pump(0.6)
    check(modeless.current("arrangements") is None, "it closes with the document")


def main():
    timer = QtCore.QTimer()
    timer.timeout.connect(close_modal)
    timer.start(100)
    window = Gui.getMainWindow()
    window.showNormal()
    window.resize(1000, 700)
    only = os.environ.get("NXSTYLE_ONLY", "")
    for job in (mirror, replace, sets, freedom, arrangements):
        if only and only not in job.__name__:
            continue
        try:
            job()
        except Exception:
            check(False, f"{job.__name__} ran to the end", traceback.format_exc())
        finally:
            from nxstyle import feature_ui
            if feature_ui.current() is not None:
                feature_ui.current().cancel()
            if Gui.Control.activeDialog():
                Gui.Control.closeDialog()
            for d in list(App.listDocuments()):
                App.closeDocument(d)
            pump(0.05)
    check(not modal, "nothing opened a blocking dialog", modal)


try:
    main()
except Exception:
    check(False, "ran to the end", traceback.format_exc())
print(f"{passed} passed, {len(failures)} failed", flush=True)
sys.exit(1 if failures else 0)
