# SPDX-License-Identifier: LGPL-2.1-or-later
"""The analysis, layer, part family, reuse library and calculator windows in the real window: none blocks FreeCAD, a
body can be picked while they are open, they follow the part, and closing them leaves nothing behind.

    python launch_nx.py --run tests/fc_analysis_dialogs.py
"""

import os
import sys
import tempfile
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtWidgets

V = App.Vector
failures = []
passed = 0
modal = []
copied = []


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


def until(done, seconds=15):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        pump(0.05)
    return bool(done())


def close_modal():
    w = QtWidgets.QApplication.activeModalWidget()
    if w is not None:
        modal.append(w.windowTitle() or type(w).__name__)
        w.close()


def pick(root, sub="", point=(0, 0, 0)):
    Gui.Selection.addSelection(root.Document.Name, root.Name, sub, *point)
    pump(0.1)


def overlays():
    graph = Gui.ActiveDocument.ActiveView.getSceneGraph()
    return sum(graph.getChild(i).getName().getString() == "NXAnalysisOverlay" for i in range(graph.getNumChildren()))


def started(command, key):
    from nxstyle import modeless
    modal.clear()
    Gui.runCommand(command)
    pump(0.1)
    d = modeless.current(key)
    check(d is not None and d.isVisible() and not d.isModal() and not modal, f"{command[8:]} opens without blocking", modal)
    return d


def ended(d, key):
    from nxstyle import modeless
    d.close()
    pump(0.1)
    check(modeless.current(key) is None and overlays() == 0, f"{key} leaves nothing in the view", overlays())


ANALYSES = (("NXStyle_FaceAnalysis", "NXFaceAnalysisDialog"), ("NXStyle_DFMCheck", "NXDFMCheckDialog"),
            ("NXStyle_InertiaDFA", "NXInertiaDFADialog"), ("NXStyle_ModelHealth", "NXModelHealthDialog"))


def analyses():
    doc = App.newDocument("Analyses")
    doc.UndoMode = 1
    part = doc.addObject("Part::Box", "Part")
    part.Length, part.Width, part.Height = 40, 30, 20
    other = doc.addObject("Part::Cylinder", "Other")
    other.Placement.Base = V(80, 0, 0)
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    colours = [list(o.ViewObject.DiffuseColor) for o in (part, other)]
    doc.clearUndos()
    for command, key in ANALYSES:
        Gui.Selection.clearSelection()
        d = started(command, key)
        check(d.target is None and d.pick.isChecked() and "Select" in d.name.text(), f"{key} asks for the body: two are shown", d.name.text())
        pick(part, "Face1")
        check(d.target is not None and d.target.obj == part and d.result is not None and not d.pick.isChecked(),
              f"{key} takes the body picked", d.message.text())
        check(overlays() == 1 and not Gui.Selection.getSelection(), f"{key} draws in the view", overlays())
        before = d.text.text(), d.report()
        part.Height = 60
        doc.recompute()
        check(until(lambda: d.report() != before[1] or key == "NXModelHealthDialog", 10), f"{key} follows the part")
        part.Height = 20
        doc.recompute()
        pump(0.5)
        d.pick.click()
        pick(other, "Face1")
        check(d.target.obj == other, f"{key} takes another body", d.target.label)
        d.copy_report()
        check(copied and d.target.label in copied.pop() and "on the clipboard" in d.message.text(), f"{key} copies its report")
        ended(d, key)
    check(doc.UndoNames == [] or all("Analy" not in n for n in doc.UndoNames), "the analyses make no undo step", doc.UndoNames)
    check([list(o.ViewObject.DiffuseColor) for o in (part, other)] == colours, "the bodies keep their colours")

    # every way of looking at a face, and a row to its face and back
    Gui.Selection.clearSelection()
    pick(part)
    d = started("NXStyle_FaceAnalysis", "NXFaceAnalysisDialog")
    check(d.target.obj == part, "a body selected before is taken")
    for i in range(d.mode.count()):
        d.mode.setCurrentIndex(i)
        pump(0.1)
        text = d.message.text()
        check(d.result is not None or "straight" in text, f"face analysis {d.mode.currentText()}", text)
    d.mode.setCurrentIndex(0)
    d.table.selectRow(2)
    check(d.overlay.showing("mark"), "a row outlines its face")
    name = d.table.item(2, 0).text()
    pick(part, "Face5", (1, 1, 0))
    row = d.table.selectionModel().selectedRows()[0].row()
    check(d.table.item(row, 0).text() == "Face5" and "Face5" in d.message.text(), "a face picked chooses its row", (name, d.message.text()))
    d.pull.setCurrentIndex(d.pull.count() - 1)
    pump(0.3)
    check("Click" in d.message.text(), "the pull direction asks for a face", d.message.text())
    Gui.Selection.clearSelection()
    pick(part, "Face1", (0, 1, 1))
    check(until(lambda: d.result is not None) and abs(d.result["pull_dir"][0]) > 0.999, "the pull direction from a face",
          d.message.text())
    doc.removeObject(part.Name)
    doc.recompute()
    d.run()
    check(d.target is None and "gone" in d.message.text(), "a body deleted meanwhile", d.message.text())
    App.closeDocument(doc.Name)
    from nxstyle import modeless
    left = modeless.current("NXFaceAnalysisDialog")
    check(until(lambda: modeless.current("NXFaceAnalysisDialog") is None or not left.isVisible(), 5), "closes with its document")


def in_an_assembly():
    doc = App.newDocument("InAssembly")
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    source = doc.addObject("Part::Box", "Source")
    source.Visibility = False
    parts = []
    for i in range(2):
        c = asm.newObject("App::Link", f"Block{i}")
        c.LinkedObject, c.Placement.Base = source, V(50 * i, 0, 0)
        parts.append(c)
    doc.recompute()
    d = started("NXStyle_InertiaDFA", "NXInertiaDFADialog")
    d.pick.setChecked(True)
    pick(asm, "Block1.Face1")
    check(d.target is not None and d.target.obj == parts[1] and close(d.result["inertia"]["cog_mm"][0], 55),
          "a component is analysed where it stands", d.message.text())
    ended(d, "NXInertiaDFADialog")
    App.closeDocument(doc.Name)


def compare():
    doc = App.newDocument("Compare")
    doc.UndoMode = 1
    old, new = doc.addObject("Part::Feature", "Old"), doc.addObject("Part::Feature", "New")
    old.Shape = Part.makeBox(20, 20, 10)
    new.Shape = Part.makeBox(20, 20, 10).cut(Part.makeCylinder(3, 10, V(10, 10, 0))).fuse(Part.makeBox(5, 5, 5, V(0, 0, 10)))
    doc.recompute()
    doc.clearUndos()
    Gui.Selection.clearSelection()
    key = "NXModelCompareDialog"
    d = started("NXStyle_ModelCompare", key)
    pick(new, "Face1")
    check(d.target.obj == new and d.pick_reference.isChecked(), "compare: the changed body, then its reference")
    pick(old, "Face1")
    v = d.result and d.result["volume"]
    check(v and close(v["added_volume_mm3"], 125) and close(v["removed_volume_mm3"], 282.743, 1e-3), "compare: what changed", d.message.text())
    check(not old.Visibility and new.Visibility, "compare: the reference steps aside")
    path = os.path.join(tempfile.mkdtemp(), "old.step")
    old.Shape.exportStep(path)
    d.load(path)
    check(old.Visibility and close(d.result["volume"]["added_volume_mm3"], 125), "compare: a revision from a file", d.message.text())
    check(not doc.UndoNames, "compare: no undo step", doc.UndoNames)
    d._keep()
    check(doc.getObject("NXModelCompareOverlay") is not None and len(doc.UndoNames) == 1, "compare: kept as bodies in one step")
    doc.undo()
    new.Placement.Base = V(100, 0, 0)
    doc.recompute()
    d.pick_reference.setChecked(True)
    Gui.Selection.clearSelection()
    pick(old, "Face1")
    check(d.own.isChecked() and close(d.result["volume"]["added_volume_mm3"], 125), "compare: bodies side by side", d.text.text())
    ended(d, key)
    check(old.Visibility, "compare: the reference is shown again")
    App.closeDocument(doc.Name)


def layers():
    from nxstyle import layers_ui
    doc = App.newDocument("Layers")
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Box")
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    doc.recompute()
    Gui.Selection.clearSelection()
    d = started("NXStyle_LayerSettings", "NXLayerSettingsDialog")
    table = {d._layer(r): d.table.item(r, 3).text() for r in range(d.table.rowCount())}
    check(table == {1: "1", 21: "1"}, "layers: what is on each", table)
    row = [d._layer(r) for r in range(d.table.rowCount())].index(21)
    d.table.item(row, 1).setCheckState(QtCore.Qt.Unchecked)
    pump(0.1)
    check(not sketch.Visibility and box.Visibility, "layers: a layer hidden")
    doc.undo()
    pump(0.6)
    check(sketch.Visibility and layers_ui.load_layers(doc).state_of(21) == "selectable", "layers: undone in one step", doc.UndoNames)
    d.work_spin.setValue(7)
    pump(0.1)
    new = doc.addObject("Part::Box", "New")
    doc.recompute()
    pump(0.1)
    check(layers_ui.object_layer(new) == 7, "layers: a new object is on the work layer", layers_ui.object_layer(new))
    pick(box)
    pump(0.6)
    check("Box (1)" in d.selected.text() and d.move_button.isEnabled(), "layers: the layer of what is selected", d.selected.text())
    d.target.setValue(30)
    d.move_button.click()
    pump(0.1)
    check(layers_ui.object_layer(box) == 30, "layers: moved", d.message.text())
    row = [d._layer(r) for r in range(d.table.rowCount())].index(30)
    d.table.item(row, 2).setCheckState(QtCore.Qt.Checked)
    pump(0.1)
    check(box.Visibility and not box.ViewObject.Selectable, "layers: shown but not selectable")
    holder = doc.getObject("NXLayerSettingsStore")
    check(not holder.ViewObject.ShowInTree, "layers: the store is not in the tree")
    d.close()
    App.closeDocument(doc.Name)


def library():
    from nxstyle import modeless
    doc = App.newDocument("Library")
    doc.UndoMode = 1
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(40, 40, 10).cut(Part.makeCylinder(4.5, 10, V(20, 20, 0)))
    doc.recompute()
    Gui.Selection.clearSelection()
    d = started("NXStyle_ReuseLibrary", "NXReuseLibraryDialog")
    edge = next(f"Edge{i}" for i, e in enumerate(plate.Shape.Edges, 1)
                if type(e.Curve).__name__ == "Circle" and close(e.CenterOfMass.z, 10))
    pick(plate, edge, (24.5, 20, 10))
    check(until(lambda: d.size.currentData() == "M8", 2), "reuse: the size that fits the hole", (d.size.currentData(), d.place.text()))
    d.insert.click()
    pump(0.1)
    screw = next((o for o in doc.Objects if getattr(o, "NXReusePart", "")), None)
    check(screw is not None and screw.Placement.Base.isEqual(V(20, 20, 10), 1e-6) and close(screw.Shape.BoundBox.ZMin, -10)
          and d.isVisible(), "reuse: on the hole, its head up", d.message.text())
    check(len(doc.UndoNames) == 1, "reuse: one undo step", doc.UndoNames)
    d.close()
    App.closeDocument(doc.Name)
    check(until(lambda: modeless.current("NXReuseLibraryDialog") is None, 3), "reuse: closed")


def families():
    from nxstyle import expressions_host
    doc = App.newDocument("Family")
    doc.UndoMode = 1
    d = started("NXStyle_PartFamilies", "NXPartFamilyDialog")
    check("no expressions" in d.status.text() and d.grid.rowCount() == 0, "family: says what is missing", d.status.text())
    d.close()
    pump(0.1)
    sheet = expressions_host.ensure_sheet(doc)
    expressions_host.apply_rows(doc, sheet, [{"name": "Length", "formula": "10 mm", "cell": ""}])
    box = doc.addObject("Part::Box", "Box")
    box.setExpression("Length", "Expressions.Length")
    doc.recompute()
    d = started("NXStyle_PartFamilies", "NXPartFamilyDialog")
    d.columns.topLevelItem(0).child(0).setCheckState(0, QtCore.Qt.Checked)
    d._add_row()
    d.grid.item(0, 1).setText("25")
    d._verify()
    check("Valid" in d.status.text() and close(box.Length.Value, 10), "family: verified without a change", d.status.text())
    d.grid.selectRow(0)
    d._apply_row()
    check(close(box.Length.Value, 25), "family: applied", d.status.text())
    folder = tempfile.mkdtemp()
    d._create(folder)
    check(len(os.listdir(folder)) == 1 and close(box.Length.Value, 25) and doc.Label == "Family", "family: written", d.status.text())
    d.close()
    App.closeDocument(doc.Name)


def calculators():
    for command, key in (("NXStyle_ToleranceND", "NXToleranceNDDialog"), ("NXStyle_ToleranceAllocation", "NXToleranceAllocationDialog"),
                         ("NXStyle_FastenerJoint", "NXFastenerJointDialog")):
        d = started(command, key)
        check(len(d.output.toPlainText()) > 60, f"{key} answers", d.output.toPlainText())
        if key == "NXToleranceNDDialog":
            d.table.item(0, 1).setText("55")
            check(until(lambda: d.last and abs(d.last["nominal"] - 57.6314) < 1e-3, 3), "the answer follows the table", d.output.toPlainText()[:90])
            d.close()
            pump(0.1)
            d = started(command, key)
            check(d.table.item(0, 1).text() == "55", "what was typed is kept")
            d.table.item(0, 1).setText("50")
        d.close()
        pump(0.1)


def main():
    from nxstyle import qt
    qt.copy_text = lambda text: copied.append(text) or True          # the clipboard is the user's
    timer = QtCore.QTimer()
    timer.timeout.connect(close_modal)
    timer.start(300)
    only = os.environ.get("NXSTYLE_ONLY", "")
    for part in (analyses, in_an_assembly, compare, layers, library, families, calculators):
        if only and only not in part.__name__:
            continue
        start = time.monotonic()
        try:
            part()
        except Exception:
            traceback.print_exc()
            failures.append(part.__name__)
        for name in list(App.listDocuments()):
            App.closeDocument(name)
        pump(0.5)
        print(f"{part.__name__}: {time.monotonic() - start:.1f} s", flush=True)
    timer.stop()
    print(f"{passed} passed, {len(failures)} failed: {failures}", flush=True)
    return 1 if failures else 0


try:
    code = main()
except Exception:
    traceback.print_exc()
    code = 1
sys.exit(code)
