# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly Constraints, Pattern Component, WAVE Geometry Linker, Exploded View, Mirror Assembly, Replace Component,
Reference Sets, Arrangements and Show Degrees of Freedom in the real window:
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


def started(command, *picked):
    """Run a command; picked: (assembly, path) selected before it."""
    from nxstyle import feature_ui
    Gui.Selection.clearSelection()
    pump()
    for asm, path in picked:
        Gui.Selection.addSelection(asm.Document.Name, asm.Name, path)
    modal.clear()
    Gui.runCommand(command)
    pump()
    panel = feature_ui.current()
    check(panel is not None and not modal, f"{command[8:]} opens with {len(picked) or 'nothing'} selected", modal)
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
    end = time.monotonic() + 6
    while modeless.current("arrangements") is not None and dlg.isVisible() and time.monotonic() < end:
        pump(0.1)
    check(modeless.current("arrangements") is None or not dlg.isVisible(), "it closes with the document")


def flat(comp, z):
    """The flat face of a component at this height of its own part."""
    return next(f"Face{i}" for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1)
                if type(f.Surface).__name__ == "Plane" and abs(f.BoundBox.ZMin - z) < 1e-6 and f.BoundBox.ZLength < 1e-6)


def round_face(comp):
    return next(f"Face{i}" for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")


def tap(asm, *paths):
    for path in paths:
        Gui.Selection.addSelection(asm.Document.Name, asm.Name, path)
        pump()


def set_type(panel, label):
    panel.type_list.setCurrentIndex(panel.type_list.findData(label))
    panel._type_chosen(label)
    pump()


def constraints():
    from nxstyle import assembly_host as host
    doc, asm, parts, _src = build()
    pin, plate = parts["Pin2"], parts["Plate"]
    home, count = App.Placement(pin.Placement), len(host.joints(asm))
    top, end = "Plate." + flat(plate, 5), "Pin2." + flat(pin, 0)

    panel = started("NXStyle_TouchAlign")
    check(panel.kind == "Touch Align" and panel.active == "pair", "Touch/Align opens on its type", (panel.kind, panel.active))
    tap(asm, "Plate." + round_face(plate))
    check(not panel.picks["pair"] and "flat face" in panel.refused["pair"], "it says what it takes", panel.refused)
    tap(asm, top)
    tap(asm, "Plate." + flat(plate, 0))
    check(len(panel.picks["pair"]) == 1 and "both are on Plate" in panel.refused["pair"], "two faces of one part are refused",
          panel.refused)
    tap(asm, end)
    check(panel.error is None and len(host.joints(asm)) == count + 1 and close(pin.Shape.BoundBox.ZMin, 5),
          "the parts come together at once, before OK", (panel.error, pin.Shape.BoundBox))
    choose(panel, "Orientation", "align")
    pump()
    check(panel.error is None and close(pin.Shape.BoundBox.ZMax, 5) and len(host.joints(asm)) == count + 1,
          "Align turns it over, still one constraint", (panel.error, pin.Shape.BoundBox))
    set_type(panel, "Distance")
    tap(asm, *([] if panel.picks["pair"] else [top, end]))
    choose(panel, "Orientation", "touch")
    panel.fields["Distance"].set_value_mm(12)
    panel._chosen()
    pump()
    check(panel.error is None and close(pin.Shape.BoundBox.ZMin, 17), "the same picks as a Distance",
          (panel.error, pin.Shape.BoundBox, panel.picks))
    finish(panel)
    joint = [j for j in host.joints(asm) if j.Label.startswith("Distance")]
    check(len(joint) == 1 and len(doc.UndoNames) == 1 and joint[0].ViewObject.Proxy is not None,
          "OK: one constraint, one undo step, in the tree with its icon", (doc.UndoNames, joint))
    doc.undo()
    pump()
    check(pin.Placement.isSame(home, 1e-6) and len(host.joints(asm)) == count, "undo takes both back", pin.Placement)

    sides = "Pin2." + round_face(pin), "Plate." + round_face(plate)
    Gui.Selection.clearSelection()
    tap(asm, *sides)
    Gui.runCommand("NXStyle_Fit")
    pump(0.3)
    from nxstyle import feature_ui
    panel = feature_ui.current()
    check(len(panel.picks["pair"]) == 2 and panel.error is None and close(pin.Shape.BoundBox.Center.x, 28, 1e-3),
          "cylinders selected before Fit are taken", (panel.picks, panel.refused, panel.error))
    set_type(panel, "Touch Align")
    check(not panel.picks["pair"] and pin.Placement.isSame(home, 1e-6), "a type drops picks it cannot use", panel.picks)
    panel.cancel()
    pump()

    panel = started("NXStyle_Fit")
    tap(asm, "Pin2." + round_face(pin), "Plate." + round_face(plate))
    box = pin.Shape.BoundBox
    check(panel.error is None and close(box.Center.x, 28, 1e-3) and close(box.Center.y, 12, 1e-3), "Fit centers the pin in the hole",
          (panel.error, box))
    panel.activate("seats")
    tap(asm, top, end)
    check(panel.error is None and len(panel.picks["seats"]) == 2 and min(abs(pin.Shape.BoundBox.ZMin - 5), abs(
        pin.Shape.BoundBox.ZMax - 5)) < 1e-4, "seat faces seat it", (panel.error, panel.picks, pin.Shape.BoundBox))
    panel.reject()
    Gui.Control.closeDialog()
    pump()
    check(pin.Placement.isSame(home, 1e-6) and len(host.joints(asm)) == count and len(doc.UndoNames) == 0,
          "Cancel leaves nothing", (pin.Placement, doc.UndoNames))

    panel = started("NXStyle_Bond")
    tap(asm, "Pin2.Face1", "Plate.Face1")
    check(panel.error is None and len(host.joints(asm)) == count + 1 and pin.Placement.isSame(home, 1e-6),
          "Bond welds them where they stand", (panel.error, pin.Placement))
    set_type(panel, "Fix")
    tap(asm, "Plate.Face1")
    check(panel.error is not None and "fixed already" in panel.error, "a fixed part is not fixed twice", panel.error)
    tap(asm, "Pin2.Face1")
    check(panel.error is None and host.is_fixed(asm, pin), "Fix", (panel.error, panel.picks))
    finish(panel)
    check(host.is_fixed(asm, pin) and len(doc.UndoNames) == 1, "Fix on OK", doc.UndoNames)


def patterns():
    from nxstyle import assembly_constraint_ui
    doc, asm, parts, _src = build()
    pin = parts["Pin2"]
    width = pin.Shape.BoundBox.XLength
    panel = started("NXStyle_PatternComponent")
    tap(asm, "Pin2.Face1")
    check(panel.error is None and pin.ElementCount == 3 and close(pin.Shape.BoundBox.XLength, width + 50),
          "a pattern is previewed as soon as the component is picked", (panel.error, pin.Shape.BoundBox))
    panel.fields["Count"].setValue(4)
    panel.fields["Pitch"].set_value_mm(10)
    choose(panel, "Along", "Y")
    panel.fields["Reverse"].setChecked(True)
    pump()
    box = pin.Shape.BoundBox
    check(panel.error is None and close(box.YLength, width + 30, 1e-3) and close(box.YMin, -34, 1e-3) and close(box.XLength, width, 1e-3),
          "count, pitch, direction and its reverse", (panel.error, box))
    finish(panel)
    check(pin.ElementCount == 4 and len(doc.UndoNames) == 1, "one undo step", doc.UndoNames)
    panel = assembly_constraint_ui.pattern_component(pin)
    pump()
    check(panel.fields["Count"].value() == 4 and close(panel.fields["Pitch"].value_mm(), 10)
          and panel.fields["Along"].currentData() == "kept" and close(pin.Shape.BoundBox.YMin, -34, 1e-3),
          "again on it: its own pattern, to be changed", (panel.fields["Count"].value(), pin.Shape.BoundBox, panel.error))
    panel.fields["Count"].setValue(2)
    panel._chosen()
    finish(panel)
    check(pin.ElementCount == 2 and close(pin.Shape.BoundBox.YMin, -14, 1e-3), "changed", pin.Shape.BoundBox)
    doc.undo()
    doc.undo()
    pump()
    panel = started("NXStyle_PatternComponent")
    set_type(panel, "Circular")
    check(panel.fields["Along"].currentData() == "X", "a new pattern does not start from the last component's direction")
    tap(asm, "Pin2.Face1")
    panel.fields["Count"].setValue(3)
    choose(panel, "Along", "picked")
    panel.activate("along")
    tap(asm, "Plate." + round_face(parts["Plate"]))
    pump()
    check(panel.error is None and pin.ElementCount == 3 and close(pin.Shape.BoundBox.XMin, -28, 1e-3),
          "around the axis of a hole", (panel.error, pin.Shape.BoundBox))
    panel.cancel()
    pump()
    check(not pin.ElementCount and not doc.UndoNames, "Cancel leaves the single component", (pin.ElementCount, doc.UndoNames))


def wave():
    from nxstyle import assembly_host as host
    doc, asm, parts, _src = build()
    panel = started("NXStyle_WaveLinker")
    tap(asm, "Plate." + flat(parts["Plate"], 5), "Pin.Face1")
    links = host.wave_links(doc)
    check(panel.error is None and [k["type"] for k in links] == ["face", "face"], "each face picked becomes a link",
          (panel.error, links))
    panel.fields["Whole"].setChecked(True)
    pump()
    links = host.wave_links(doc)
    check(panel.error is None and [k["type"] for k in links] == ["body", "body"], "or the whole parts", (panel.error, links))
    panel.fields["Whole"].setChecked(False)
    choose(panel, "Update", "frozen")
    finish(panel)
    links = host.wave_links(doc)
    check(len(links) == 2 and len(doc.UndoNames) == 1, "in one undo step", (links, doc.UndoNames))
    source = parts["Plate"].LinkedObject
    link = next(doc.getObject(k["name"]) for k in links if k["source_label"] == "Plate")
    source.Shape = Part.makeBox(50, 40, 5).cut(Part.makeCylinder(4, 5, V(28, 12, 0)))
    doc.recompute()
    before = link.Shape.BoundBox.XLength
    panel = started("NXStyle_WaveLinker")
    set_type(panel, "Update Links")
    choose(panel, "Link", link.Name)
    finish(panel)
    check(close(before, 40) and close(link.Shape.BoundBox.XLength, 50), "Update on demand updates when asked",
          (before, link.Shape.BoundBox, panel.error))


def explode():
    from nxstyle import assembly_host as host
    doc, asm, parts, _src = build()
    pins = parts["Pin"], parts["Pin2"]
    home = [c.Shape.BoundBox.Center for c in pins]

    def off():
        return [round((c.Shape.BoundBox.Center - h).Length, 3) for c, h in zip(pins, home)]
    panel = started("NXStyle_ExplodedView")
    tap(asm, "Pin.Face1", "Pin2.Face1")
    check(panel.error is None and off() == [30, 30], "the parts move apart while the dialog is open", (panel.error, off()))
    choose(panel, "Way", "Z")
    panel.fields["Distance"].set_value_mm(45)
    panel._chosen()
    pump()
    check(panel.error is None and off() == [45, 45] and close(pins[0].Shape.BoundBox.Center.z - home[0].z, 45),
          "along Z, further", (panel.error, off()))
    finish(panel)
    lines = doc.getObject(host.exploded_views(asm)[0].Name + "Tracelines")
    check(off() == [45, 45] and len(lines.Shape.Edges) == 2 and len(doc.UndoNames) == 1, "one undo step, with tracelines",
          (off(), doc.UndoNames))
    panel = started("NXStyle_ExplodedView", (asm, "Pin.Face1"))
    check(panel.kind == "Edit Exploded View", "a part picked on an exploded assembly moves further in that view", panel.kind)
    choose(panel, "Way", "X")
    panel.fields["Distance"].set_value_mm(20)
    panel._chosen()
    pump()
    finish(panel)
    lines = doc.getObject(host.exploded_views(asm)[0].Name + "Tracelines")
    at = pins[0].Shape.BoundBox.Center - home[0]
    check(close(at.x, 20) and close(at.z, 45) and off()[1] == 45 and len(host.exploded_views(asm)) == 1 and
          len(lines.Shape.Edges) == 3 and len(doc.UndoNames) == 2, "its traceline turns the corner, in one undo step",
          (panel.error, at, off(), doc.UndoNames))
    panel = started("NXStyle_ExplodedView")
    check(panel.kind == "Saved Exploded View" and panel.error is None and off() == [0, 0],
          "opened on an exploded assembly it offers to restore it", (panel.kind, panel.error, off()))
    finish(panel)
    check(off() == [0, 0] and not any(j.Suppressed for j in host.joints(asm) if hasattr(j, "Suppressed")),
          "restored, constraints and all", off())
    panel = started("NXStyle_ExplodedView", (asm, "Pin."))
    check(panel.kind == "New Exploded View" and len(panel.picks["components"]) == 1,
          "a part picked before the command is taken over after a restore too", (panel.kind, panel.error, panel.picks))
    panel.cancel()
    Gui.Selection.clearSelection()
    panel = started("NXStyle_ExplodedView")
    set_type(panel, "Saved Exploded View")
    choose(panel, "Act", "drawing")
    check(not [o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawPage")], "no sheet before OK")
    finish(panel)
    check(len([o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawPage")]) == 1 and off() == [0, 0], "drawn on a sheet",
          (panel.error, off()))
    panel = started("NXStyle_ExplodedView")
    set_type(panel, "Saved Exploded View")
    choose(panel, "Act", "delete")
    finish(panel)
    check(not host.exploded_views(asm) and off() == [0, 0], "deleted", (panel.error, off()))


def main():
    timer = QtCore.QTimer()
    timer.timeout.connect(close_modal)
    timer.start(100)
    window = Gui.getMainWindow()
    window.showNormal()
    window.resize(1000, 700)
    only = os.environ.get("NXSTYLE_ONLY", "")
    for job in (constraints, patterns, wave, explode, mirror, replace, sets, freedom, arrangements):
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
