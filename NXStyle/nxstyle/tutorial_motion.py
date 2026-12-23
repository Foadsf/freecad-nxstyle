# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motion tutorials, on JModelica (our designs, not from a book):

  BD  a crank-rocker linkage: read as a mechanism, driven, solved, animated, plotted and exported; then a longer
      crank from the spreadsheet, solved again; the rocker's swing compared with the triangle it follows from
"""

import math
import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, commands, motion_ui
from .qt import QtWidgets

SAME, DIFFERS, FAIL = "same", "differs", "FAILED"


def _out():
    return os.environ.get("NXSTYLE_TUTORIAL_OUT", "")


def swing(crank, coupler, rocker, base):
    """The angle a crank-rocker's rocker swings through: its ends are where crank and coupler line up."""
    ends = [math.acos((base ** 2 + rocker ** 2 - (coupler + s * crank) ** 2) / (2 * base * rocker)) for s in (1, -1)]
    return math.degrees(ends[0] - ends[1])


class MotionTutorials:
    """Mixin for tutorial.Replay."""

    def BD_STEPS(self):
        return [self.p_modeling, self.bd_app, self.bd_example, self.bd_check, self.bd_solution, self.bd_driver,
                self.bd_solve, self.bd_solved, self.bd_play, self.bd_graph, self.bd_export, self.bd_longer, self.bd_again,
                self.bd_end]

    # ------------------------------------------------------------- helpers
    def mo_information(self):
        box = commands._info_dialog and commands._info_dialog.findChild(QtWidgets.QPlainTextEdit)
        return box.toPlainText() if box else ""

    def mo_field(self, name):
        return motion_ui.shown["panel"].form.findChild(QtWidgets.QWidget, name)

    def mo_ok(self):
        """OK by MB2 as in NX, once the dialog that has just opened is on the screen, and until it has closed."""
        from .tutorial import qtest
        qtest().qWait(500)
        how = self.p_ok()
        for _ in range(50):
            if not Gui.Control.activeDialog():
                break
            qtest().qWait(100)
        return how

    def mo_wait(self, limit=300):
        """Until the background work is done, FreeCAD working on meanwhile."""
        from .tutorial import qtest
        end = time.monotonic() + limit
        while background.busy() and time.monotonic() < end:
            qtest().qWait(200)
        qtest().qWait(300)
        return not background.busy()

    def mo_shot(self, name):
        for _ in range(3):
            Gui.updateGui()
            QtWidgets.QApplication.processEvents()
            time.sleep(0.05)
        self.shot(name)

    def mo_app(self):
        b, where = self.click_ribbon("Motion", tab="Application")
        self.info["Motion application button"] = where
        self.wait = 2500

    def mo_result(self):
        found = motion_ui.results.get((App.ActiveDocument.Name, motion_ui.current().Name))
        return found.solution if found else None

    # ------------------------------------------------------------- BD
    def bd_app(self):
        self.tutorial = "BD: Driving a crank-rocker linkage (Motion)"
        self.mo_app()

    def bd_example(self):
        app = (getattr(self.shell, "current_app", None) or {}).get("id")
        self.step("Application > Motion", "ribbon 'Application > Motion'", SAME if app == "motion" else FAIL,
                  f"application {app}; tabs {self.shell.ribbon.tab_names()}")
        before = set(App.listDocuments())
        b, where = self.click_ribbon("Four-Bar Linkage")
        new = sorted(set(App.listDocuments()) - before)
        self._bd_doc = new[0] if new else ""
        doc = App.ActiveDocument
        self.step("Open the linkage: base 180, crank 60, coupler 150, rocker 120, steel",
                  where, DIFFERS if new and doc.getObject("Lengths") else FAIL,
                  "an assembly of four bars with their material and four Revolute joints; the lengths are in a spreadsheet. "
                  "In NX you would make the links and joints in Motion; here they are the assembly's own")
        self.wait = 500

    def bd_check(self):
        _b, where = self.click_ribbon("Mechanism Check")
        text = self.mo_information()
        ok = "1 degree(s) of freedom" in text and "3 redundant" in text
        self.step("What moves: links, joints, degrees of freedom", where, SAME if ok else FAIL, " ".join(text.split())[:700])
        self.mo_shot("BD_check.png")
        if commands._info_dialog is not None:
            commands._info_dialog.close()
        self.wait = 300

    def bd_solution(self):
        _b, where = self.click_ribbon("Solution")
        self.mo_field("duration").setValue(2.0)
        self.mo_field("steps").setValue(360)
        how = self.mo_ok()
        sim = motion_ui.current(quiet=True)
        self.step("Solution: 2 s in 360 steps", f"{where}; {how} = OK", SAME if sim and sim.Steps == 360 else FAIL,
                  f"gravity {tuple(sim.Gravity) if sim else ''} m/s2")
        self.wait = 300

    def bd_driver(self):
        doc = App.ActiveDocument
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "A")
        _b, where = self.click_ribbon("Driver")
        joint = self.mo_field("Joint").currentText()
        self.mo_field("Velocity").setValue(180)
        self.mo_shot("BD_driver.png")
        how = self.mo_ok()
        drivers = [o for o in doc.Objects if o.Name.startswith("MotionDriver")]
        self.step("Driver on the crank's joint: constant, 180 degrees per second", f"joint A selected; {where}; {how} = OK",
                  SAME if joint == "A" and len(drivers) == 1 else FAIL, f"joint {joint}")
        self.wait = 300

    def bd_solve(self):
        self._bd_begin = time.monotonic()
        _b, self._bd_where = self.click_ribbon("Solve")
        self.mo_wait()
        self.wait = 300

    def bd_solved(self):
        s, text = self.mo_result(), self.mo_information()
        if s is None:
            self.step("Solve", self._bd_where, FAIL, text)
            return
        angle = [math.degrees(x) for x in s.coordinate(3)]
        found, exact = max(angle) - min(angle), swing(60, 150, 120, 180)
        ok = abs(found - exact) < 0.01 and "driver: up to" in text
        self.step("Solve", self._bd_where, SAME if ok else FAIL,
                  f"{time.monotonic() - self._bd_begin:.0f} s, mostly compiling. The rocker swings through {found:.3f} degrees; "
                  f"the two triangles where crank and coupler line up give {exact:.3f}. {' '.join(text.split())[:500]}")
        if commands._info_dialog is not None:
            commands._info_dialog.close()
        self.mo_field("animationSlider").setValue(200)
        self.mo_shot("BD_animation.png")
        self.wait = 300

    def bd_play(self):
        from .tutorial import qtest
        crank = App.ActiveDocument.getObject("Crank")
        self.mo_field("animationSlider").setValue(0)
        start = App.Placement(crank.Placement)
        self.mo_field("animationSpeed").setValue(2)
        self.mo_field("animationPlay").click()
        turned = 0.0
        end = time.monotonic() + 20
        while self.mo_field("animationPlay").isChecked() and time.monotonic() < end:
            qtest().qWait(30)
            turned = max(turned, math.degrees(crank.Placement.Rotation.multiply(start.Rotation.inverted()).Angle))
        frame = self.mo_field("animationSlider").value()
        motion_ui.shown["panel"].reject()
        back = crank.Placement.isSame(start, 1e-9)
        self.step("Animation: Play, then Close", "Animation panel: speed 2, Play, Close",
                  SAME if frame == 360 and turned > 90 and back else FAIL,
                  f"played to frame {frame}; closing put the parts back: {back}")
        self.wait = 300

    def bd_graph(self):
        window = motion_ui.graph()
        window.choose({"A driver torque", "D angle"})
        QtWidgets.QApplication.processEvents()
        window.canvas.draw()
        try:
            window.grab().save(os.path.join(_out(), "BD_graph.png"))
        except Exception as e:
            self.info["BD_graph.png"] = str(e)
        units = [a.get_ylabel() for a in window.figure.axes]
        self.step("Graph: the driver's torque and the rocker's angle", "ribbon 'Home > Analysis > Graph', two quantities ticked",
                  SAME if sorted(units) == ["N m", "deg"] else FAIL, f"axes {units}")
        window.close()
        self.wait = 300

    def bd_export(self):
        s = self.mo_result()
        path = os.path.join(_out(), "BD_linkage.csv")
        s.write_csv(path)
        rows = open(path, encoding="utf-8-sig").read().splitlines()
        self.step("Export the results for a spreadsheet", "the file that 'Home > Analysis > Export Results' writes",
                  SAME if len(rows) == 362 else FAIL, f"{len(rows) - 1} times, {rows[0].count(',') + 1} columns")
        self.wait = 300

    def bd_longer(self):
        import numpy as np
        doc = App.ActiveDocument
        self._bd_peak = float(np.abs(self.mo_result().drive(0)).max())
        doc.getObject("Lengths").set("crank", "=70 mm")
        doc.recompute()
        doc.getObject("Assembly").solve()
        self._bd_begin = time.monotonic()
        _b, self._bd_where = self.click_ribbon("Solve")
        self.mo_wait()
        self.wait = 300

    def bd_again(self):
        import numpy as np
        s, text = self.mo_result(), self.mo_information()
        if s is None or "driver: up to" not in text:
            self.step("A longer crank: 70, solved again", self._bd_where, FAIL, text)
            return
        angle = [math.degrees(x) for x in s.coordinate(3)]
        found, exact = max(angle) - min(angle), swing(70, 150, 120, 180)
        peak = float(np.abs(s.drive(0)).max())
        self.step("A longer crank: 70 in the spreadsheet, solved again", f"cell 'crank' of Lengths; {self._bd_where}",
                  SAME if abs(found - exact) < 0.01 and peak > self._bd_peak else FAIL,
                  f"the rocker now swings through {found:.3f} degrees (the triangles: {exact:.3f}); largest torque "
                  f"{self._bd_peak:.4f} -> {peak:.4f} N m")
        self.wait = 300

    def bd_end(self):
        if commands._info_dialog is not None:
            commands._info_dialog.close()
        if Gui.Control.activeDialog():
            motion_ui.shown["panel"].reject()
        self.wait = 300
