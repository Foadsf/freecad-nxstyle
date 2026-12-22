# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion dialogs that move parts, in a real FreeCAD with its window (not part of the unit tests):

    python launch_nx.py --run tests/fc_motion_panels.py

Whatever happens while a result is shown, the parts must come back to where they are drawn: another command that reads the
assembly, a part moved or an assembly saved after Solve, the Solution deleted, the document closed. The motion itself is
a stand-in, so JModelica is not needed. Prints one line per check, exits non-zero when one fails."""

import os
import sys
import tempfile
import time
import traceback
import types

import FreeCAD as App
import FreeCADGui as Gui
import numpy as np

from nxstyle import background, jmodelica, motion_doc, motion_examples as ex, motion_fc, motion_run, motion_ui
from nxstyle.motion_core import Pose
from nxstyle.qt import QtWidgets

V, R, P = App.Vector, App.Rotation, App.Placement
failures, said = [], []
motion_ui.tell = said.append
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


class Motion:
    """In place of a solved motion: every moving link goes 50 mm along z at each of three times."""

    def __init__(self, mechanism):
        self.mechanism, self.n, self.time = mechanism, len(mechanism.links), np.array([0.0, 0.5, 1.0])
        self.model = types.SimpleNamespace(drives={})
        self.Q = np.stack([self.pose(k).Q for k in range(3)])
        self.d = np.stack([self.pose(k).d for k in range(3)])

    def __len__(self):
        return 3

    def pose(self, k):
        pose = Pose(self.n)
        for i in range(1, self.n):
            pose.d[i] = np.array([0, 0, 0.05 * k])
        return pose

    def table(self):
        return [("Time", "s", self.time), ("x", "mm", self.time)]

    def summary(self):
        return ""

    def not_determined(self):
        return []


jmodelica.require = lambda *_a, **_k: None
motion_run.solve = lambda mechanism, *_a, **_k: Motion(mechanism)


def settle(until=lambda: True, limit=30):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        if until() and not background.busy():
            return
        time.sleep(0.02)


def solved(name, prepare=lambda asm: None):
    """(document, assembly, Solution) of a four-bar that has been solved with the Solve command."""
    doc = App.newDocument(name)
    asm = ex.fourbar(doc)[0]
    prepare(asm)
    doc.recompute()
    sim = motion_doc.create_simulation(asm)
    solve(sim)
    return doc, asm, sim


def solve(sim):
    done = []
    motion_ui.solve(sim, done.append)
    settle(lambda: done)
    said.clear()


def places(asm):
    return {c.obj.Name: P(c.obj.Placement) for c in motion_fc.components(asm)}


def same(asm, before, tol=1e-9):
    now = places(asm)
    return all(now[n].isSame(p, tol) for n, p in before.items())


def close():
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    if Gui.Control.activeDialog():
        Gui.Control.closeDialog()
    motion_ui.results.clear()
    settle()


# --------------------------------------------------------------------------
def another_command_meanwhile():
    doc, asm, sim = solved("Meanwhile")
    before = places(asm)
    panel = motion_ui.animate(sim)
    panel.slider.setValue(2)
    moved = not same(asm, before)
    motion_ui.graph().close()
    check(moved and not same(asm, before), "Graph leaves the animation's parts where they are shown")
    panel.slider.setValue(1)
    panel.reject()
    settle()
    check(same(asm, before) and not Gui.Control.activeDialog(), "after Graph during an animation, Close puts the parts back",
          {n: tuple(round(x, 3) for x in p.Base) for n, p in places(asm).items()})
    panel = motion_ui.animate(sim)
    motion_ui.graph().close()
    panel.slider.setValue(2)
    panel.keep.setChecked(True)
    panel.reject()
    kept = not same(asm, before)
    motion_ui.restore()
    check(kept and same(asm, before), "and Restore Design Position works on parts left there")
    from nxstyle import motion_panels
    Gui.Control.showDialog(motion_panels.SolutionPanel(asm, sim))
    settle()
    motion_ui.graph().close()
    check(same(asm, before), "Graph with another dialog open does not bring back an animation that was closed")


def moved_after_solve():
    def post(asm):
        o = asm.newObject("Part::Box", "Post")
        o.ShapeMaterial = ex.material("Steel-Generic")
        ex.ground(asm, o)
    doc, asm, sim = solved("Post", post)
    doc.getObject("Post").Placement = P(V(500, 0, 0), R())
    doc.recompute()
    before = places(asm)
    panel = motion_ui.animate(sim)
    here = panel is not None and doc.getObject("Post").Placement.Base.x
    if panel:
        panel.reject()
    check(here == 500 and same(asm, before), "a fixed part moved after Solve stays where it was put", here)


def edited_model():
    doc, asm, sim = solved("Edited")
    path = os.path.join(tempfile.mkdtemp(), "edited.mo")
    with open(path, "w", encoding="utf-8") as f:
        f.write(motion_ui.generate(motion_doc.read(sim)).text)
    sim.ModelFile = path
    solve(sim)
    fits = motion_ui.result("Graph", sim) is not None
    doc.getObject("Lengths").set("crank", "=55 mm")
    doc.recompute()
    stale = motion_ui.result("Graph", sim) is None
    check(fits and stale, "with an edited model, a change of the assembly makes the result old too", (fits, stale))


def saved_and_opened_again():
    doc, asm, sim = solved("Again")
    folder = tempfile.mkdtemp()
    doc.saveAs(os.path.join(folder, "Again.FCStd"))
    check(motion_ui.result("Graph", sim) is not None, "Save As keeps the result", said[-1:])
    solve(sim)
    name, sim_name = doc.Name, sim.Name
    App.closeDocument(name)
    doc = App.openDocument(os.path.join(folder, "Again.FCStd"))
    sim = doc.getObject(sim_name)
    before = places(sim.Assembly)
    panel = motion_ui.animate(sim)
    if panel:
        panel.slider.setValue(2)
        moved = not same(sim.Assembly, before)
        panel.reject()
        check(moved and same(sim.Assembly, before), "closed and opened again, the result plays on the new objects")
    else:                                                    # saying that it is not solved would do as well
        check(said, "closed and opened again, the result is refused", said[-1:])


def solution_deleted():
    doc, asm, sim = solved("Deleted")
    before = places(asm)
    panel = motion_ui.animate(sim)
    panel.slider.setValue(2)
    motion_doc.restore(sim)                                  # as deleting it in the tree does
    doc.removeObject(sim.Name)
    panel.slider.setValue(1)
    panel.reject()
    settle()
    check(not Gui.Control.activeDialog() and same(asm, before), "Close works when the Solution was deleted meanwhile")


def document_closed():
    doc, asm, sim = solved("Closed")
    panel = motion_ui.animate(sim)
    panel.play.setChecked(True)
    App.closeDocument(doc.Name)
    settle(lambda: False, 0.3)                               # the timer goes on
    panel.reject()
    settle()
    check(not Gui.Control.activeDialog(), "Close works when the document was closed meanwhile")


def edit_after_leaving():
    from nxstyle import motion_panels
    doc, asm, sim = solved("Left")
    element = motion_doc.create_element(sim, "Force", Part=motion_fc.components(asm)[1].obj)
    solve(sim)
    before = places(asm)
    panel = motion_ui.animate(sim)
    panel.slider.setValue(2)
    panel.keep.setChecked(True)
    panel.reject()
    settle()
    left, opened, made = not same(asm, before), [], motion_panels.ElementPanel
    motion_panels.ElementPanel = lambda *a: opened.append(made(*a)) or opened[-1]
    try:
        motion_panels.edit(element)                          # as a double click in the tree does
    finally:
        motion_panels.ElementPanel = made
    read = {c.obj.Name: c.placement for c in opened[0].reading.parts}
    check(left and all(read[n].isSame(p, 1e-9) for n, p in before.items()),
          "an element edited while parts are left in a position reads them where they are drawn")

def robot_position():
    from nxstyle import robot_ui
    doc = App.newDocument("Arm")
    asm = ex.arm(doc)[0]
    sim = motion_doc.create_simulation(asm)
    tip = motion_fc.components(asm)[-1].obj
    motion_doc.create_element(sim, "Robot", Part=tip)
    solve(sim)
    before = places(asm)
    panel = robot_ui.position()
    settle()
    first = np.radians([20, 30, 40, 10, 50, 5])
    panel.go(first)
    motion_ui.graph().close()
    check(not same(asm, before), "Graph leaves the arm in the position that Robot Position shows")
    panel.go(first / 2)
    panel.reject()
    settle()
    check(same(asm, before) and not Gui.Control.activeDialog(), "after Graph, closing Robot Position puts the arm back")

    # a line to a position taught with the arm in another shape
    panel = robot_ui.position()
    settle()
    panel.go(first)
    panel.duration.setValue(1.0)
    panel.add_move()
    r = panel.robot
    goal = np.radians([28, 35, 45, 15, 55, 10])
    axes, point = r.tool(goal)
    panel.go(max(r.inverse(point, axes, goal).inside, key=lambda x: np.abs(x - goal).max()))
    panel.motion.setCurrentText("Straight Line")
    panel.add_move()
    check("another arm position" in panel.message.text(), "Add Move says that a line ends in another arm position",
          panel.message.text())
    said.clear()
    robot_ui.moves()
    check("another arm position" in "".join(said), "and so does Check Moves")
    panel.reject()
    settle()
    check(same(asm, before), "and the arm is back where it is drawn")

    panel = robot_ui.position()
    settle()
    App.closeDocument(doc.Name)
    panel.go(first)
    panel.reject()
    settle()
    check(not Gui.Control.activeDialog(), "Close works on Robot Position when the document was closed meanwhile")


def clearance_dialog():
    from nxstyle import tolerance_ui
    doc, asm, sim = solved("Clearance")
    before, rows = places(asm), []
    tolerance_ui.clearance_over_motion(rows.extend)
    settle(lambda: rows)
    for p in rows:
        p.at = 2                                             # the stand-in motion makes nothing worse
    panel = tolerance_ui.ClearancePanel(sim, motion_ui.result("Clearance", sim), rows)
    motion_ui.show(panel)
    settle()
    panel.show(0)
    motion_ui.graph().close()
    check(not same(asm, before), "Graph leaves the parts where the clearance dialog shows them")
    panel.show(1)
    panel.reject()
    settle()
    check(same(asm, before) and not Gui.Control.activeDialog(), "after Graph, closing the clearance dialog puts them back")


def main():
    for step in (another_command_meanwhile, moved_after_solve, edited_model, saved_and_opened_again, solution_deleted,
                 document_closed, edit_after_leaving, robot_position,
                 clearance_dialog):
        try:
            step()
        except Exception:
            check(False, step.__name__, traceback.format_exc().strip().splitlines()[-1])
        close()
    print(f"{len(failures)} failed", flush=True)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    check(False, "the test ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
