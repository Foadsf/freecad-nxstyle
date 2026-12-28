# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology Optimization in the real window: the plate, locks and loads are picked in the model, the run previews on
the plate, OK is one undo step, Edit Parameters takes the result up again, and closing leaves nothing behind.

    python launch_nx.py --run tests/fc_topopt_ui.py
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

KEY = "NXTopologyOptimizationDialog"
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
failures = []
passed = 0


def say(line):
    """Also into a file: a run that is stopped at its time limit shows no output."""
    print(line, flush=True)
    with open(os.path.join(OUT, "progress.txt"), "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {line}\n")


def check(ok, what, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failures.append(what)
    say(f"ok {what}" if ok else f"FAIL {what}  -- {detail}")


def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 20)
        if time.monotonic() >= end:
            return


def until(done, seconds=60):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        pump(0.05)
    return bool(done())


def pick(root, sub=""):
    Gui.Selection.addSelection(root.Document.Name, root.Name, sub)
    pump(0.15)


def overlays():
    graph = Gui.ActiveDocument.ActiveView.getSceneGraph()
    return sum(graph.getChild(i).getName().getString() == "NXAnalysisOverlay" for i in range(graph.getNumChildren()))


def picture(name):
    pump(0.3)
    Gui.ActiveDocument.ActiveView.saveImage(os.path.join(OUT, name + ".png"), 1200, 800, "Current")
    from nxstyle import modeless
    if modeless.current(KEY) is not None:
        modeless.current(KEY).grab().save(os.path.join(OUT, name + "-dialog.png"))


def opened():
    from nxstyle import modeless
    Gui.runCommand("NXStyle_TopologyOptimization")
    pump(0.2)
    d = modeless.current(KEY)
    check(d is not None and d.isVisible() and not d.isModal(), "the dialog opens beside the model")
    return d


def ran(d):
    d.run_button.click()
    return until(lambda: d._task is None)


def button(d, which):
    return d.buttons.button(getattr(QtWidgets.QDialogButtonBox, which))


def picking():
    from nxstyle import modeless, topopt_fc
    doc = App.newDocument("Plate")
    doc.UndoMode = 1
    plate = topopt_fc.make_example_plate(doc)
    other = doc.addObject("Part::Box", "Other")
    other.Placement.Base = App.Vector(0, 200, 0)
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    doc.clearUndos()
    before = [o.Name for o in doc.Objects]
    d = opened()
    check(d.domain is None and d.step == "domain", "two bodies: it asks which", d.domain)
    pick(other)
    check(d.domain is None and "plate" in d.block.status.text(), "a cube is refused with the reason", d.block.status.text())
    pick(plate, "Face1")
    check(d.domain == (plate.Name, "") and d.step == "fixed", "the plate picked is taken, and the locks are next", d.domain)
    names = topopt_fc.bore_face_names(plate, topopt_fc.PlateFrame(plate.Shape))
    pick(plate, names[0])
    pick(plate, names[1])
    check([s for _n, s in d.fixed_selections] == names[:2], "two bores are locked with two clicks", d.fixed_selections)
    top = next(f"Face{i}" for i, f in enumerate(plate.Shape.Faces, 1) if f.BoundBox.ZMin > 7.9)
    pick(plate, top)
    check(len(d.fixed_selections) == 2 and "flat side" in d.block.status.text(), "a flat side is refused", d.block.status.text())
    pick(other, "Face1")
    check(len(d.fixed_selections) == 2 and "not on" in d.block.status.text(), "a face of another part is refused",
          d.block.status.text())
    Gui.Selection.clearSelection()
    d.load_block.button.click()
    pump(0.1)
    pick(plate, names[0])
    check(not d.load_selections and "locked already" in d.block.status.text(), "a locked bore cannot be loaded",
          d.block.status.text())
    pick(plate, names[2])
    check([s for _n, s in d.load_selections] == names[2:] and d.run_button.isEnabled(), "the third bore is loaded: ready",
          d.block.status.text())
    check(overlays() == 1 and d.overlay.showing("mark"), "the picks are outlined in the model")
    picture("picked")
    d.cells.setValue(48)
    d.iterations.setValue(60)
    seen = []
    real = d._show_field
    d._show_field = lambda *a: (seen.append(a[2]), real(*a))
    slowest, last = 0.0, time.monotonic()
    d.run_button.click()
    check(d._task is not None and not d.run_button.isEnabled() and not button(d, "Ok").isEnabled(), "it runs, and waits with OK")
    while d._task is not None and time.monotonic() - last < 60:
        now = time.monotonic()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 5)
        slowest = max(slowest, time.monotonic() - now)
    check(len(seen) > 3 and d.overlay.showing("faces"), "the field is seen on the plate while it runs", len(seen))
    check(d.result_shape is not None and button(d, "Ok").isEnabled(), "the result is ready", d.block.status.text())
    say(f"longest pause of the window during the run: {slowest:.2f} s")
    check([o.Name for o in doc.Objects] == before and doc.UndoCount == 0, "the preview adds nothing to the document",
          (doc.UndoCount, [o.Name for o in doc.Objects]))
    picture("density")
    d.view_stress.setChecked(True)
    picture("stress")
    d.volfrac.setValue(0.5)
    check(d.result_shape is None and not button(d, "Ok").isEnabled(), "a changed setting ends the result")
    check(ran(d) and d.result_shape is not None, "it runs again", d.block.status.text())
    step = os.path.join(OUT, "plate.step")
    d.export_step(step)
    check(os.path.getsize(step) > 1000 and "verified" in d.block.status.text(), "STEP is exported and checked")
    button(d, "Ok").click()
    pump(0.3)
    made = [o for o in doc.Objects if o.Name not in before]
    check(len(made) == 1 and made[0].Shape.isValid() and made[0].Visibility and not plate.Visibility,
          "OK makes one body and hides the plate it came from", [o.Name for o in made])
    check(doc.UndoNames == ["Topology Optimization"], "in one undo step", doc.UndoNames)
    check(modeless.current(KEY) is None and overlays() == 0, "and closes, leaving nothing in the view", overlays())
    Gui.SendMsgToActiveView("ViewFit")
    picture("body")

    result = made[0]
    Gui.Selection.addSelection(result)
    Gui.runCommand("NXStyle_EditParameters")
    pump(0.3)
    d = modeless.current(KEY)
    check(d is not None and d.existing == result.Name and d.volfrac.value() == 0.5 and d.cells.value() == 48
          and len(d.fixed_selections) == 2, "Edit Parameters brings everything back")
    check(plate.Visibility and not result.Visibility, "with the plate shown to pick on")
    d.reject()
    pump(0.2)
    check(result.Visibility and not plate.Visibility and doc.UndoCount == 1 and overlays() == 0,
          "Cancel gives the view back as it was", (result.Visibility, plate.Visibility, doc.UndoCount))
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(result)
    Gui.runCommand("NXStyle_EditParameters")
    pump(0.3)
    d = modeless.current(KEY)
    volume = result.Shape.Volume
    d.volfrac.setValue(0.6)
    ran(d)
    button(d, "Apply").click()
    pump(0.2)
    check(d.isVisible() and result.Shape.Volume > 1.1 * volume and len(doc.Objects) == len(before) + 1,
          "Apply updates the same body and stays open", (volume, result.Shape.Volume))
    check(result.Visibility and not plate.Visibility, "and shows it")
    d.close()
    pump(0.2)
    doc.undo()
    check(abs(result.Shape.Volume - volume) < 1e-6 * volume, "Undo takes the edit back", result.Shape.Volume)
    doc.undo()
    check([o.Name for o in doc.Objects] == before and plate.Visibility, "and then the body, with the plate shown again",
          (plate.Visibility, [o.Name for o in doc.Objects]))


def ended(end, errors):
    try:
        end()
    except Exception as e:
        errors.append(repr(e))


def stopping():
    from nxstyle import modeless
    doc = App.newDocument("Stopping")
    doc.UndoMode = 1
    d = opened()
    d.findChild(QtWidgets.QPushButton, "topoptExample").click()
    pump(0.2)
    check(d.run_button.isEnabled(), "the example is ready to run", d.block.status.text())
    d.iterations.setValue(500)
    d.cells.setValue(80)
    d.run_button.click()
    until(lambda: len(d.history) > 12)
    d._task.stop()
    until(lambda: d._task is None)
    check(d.result is not None and d.result.cancelled and "Stopped after" in d.block.status.text() or
          d.block.status.kind == "error", "Cancel ends the run and says what is left", d.block.status.text())
    n = len(doc.Objects)
    d.run_button.click()
    until(lambda: len(d.history) > 2)
    task = d._task
    d.close()                                               # in the middle of a run
    errors, hook = [], sys.excepthook
    sys.excepthook = lambda *e: errors.append(repr(e[1]))
    end = task.stopped
    task.stopped = lambda: ended(end, errors)
    until(lambda: not task.thread_.is_alive())
    pump(0.5)
    sys.excepthook = hook
    check(not errors, "and its end touches nothing that is gone", errors)
    check(modeless.current(KEY) is None and overlays() == 0 and len(doc.Objects) == n,
          "closing during a run stops it and leaves nothing", overlays())

    d = opened()
    plate = doc.Objects[0]
    check(d.domain == (plate.Name, ""), "the only body there is, is taken", d.domain)
    plate.Shape = Part.makeBox(100, 50, 6)
    doc.recompute()
    pump(0.2)
    check("changed" in d.block.status.text(), "a changed plate is noticed", d.block.status.text())
    doc.removeObject(plate.Name)
    doc.recompute()
    pump(0.2)
    check(d.domain is None and not d.run_button.isEnabled(), "a deleted plate is noticed", d.domain)
    App.closeDocument(doc.Name)
    check(until(lambda: modeless.current(KEY) is None or not d.isVisible(), 5), "it closes with its document")


def full_size():
    """The finest grid: the window must stay alive."""
    App.newDocument("Full")
    d = opened()
    d.findChild(QtWidgets.QPushButton, "topoptExample").click()
    pump(0.2)
    d.cells.setValue(160)
    d.iterations.setValue(12)
    start = time.monotonic()
    d.run_button.click()
    during = at_end = 0.0
    while d._task is not None and time.monotonic() - start < 200:
        now, working = time.monotonic(), d._task.thread_.is_alive()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 5)
        pause = time.monotonic() - now
        if working and d._task is not None:
            during = max(during, pause)
        else:
            at_end = max(at_end, pause)                     # the body is made here, once
    say(f"160 cells, 12 iterations: {time.monotonic() - start:.1f} s, longest pause {during:.2f} s, at the end {at_end:.2f} s")
    check(d.result_shape is not None and during < 2.0, "the window stays alive at 160 cells", f"{during:.2f} s")
    check(at_end < 6.0, "the body is made in one short pause", f"{at_end:.2f} s")
    d.close()


def main():
    only = os.environ.get("NXSTYLE_ONLY", "")
    for part in (picking, stopping, full_size):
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
        say(f"{part.__name__}: {time.monotonic() - start:.1f} s")
    say(f"{passed} passed, {len(failures)} failed: {failures}")
    return 1 if failures else 0


try:
    code = main()
except Exception:
    traceback.print_exc()
    code = 1
sys.exit(code)
