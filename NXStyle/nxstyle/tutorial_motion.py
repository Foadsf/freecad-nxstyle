# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motion tutorials, on JModelica (our designs, not from a book):

  BD  a crank-rocker linkage: read as a mechanism, driven, solved, animated, plotted and exported; then a longer
      crank from the spreadsheet, solved again; the rocker's swing compared with the triangle it follows from
  BE  a six-axis arm: its tool, a position typed in and every way to reach it, two taught moves, their torques
      solved, a payload added and solved again, the workspace and a URDF file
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

    def mo_close(self):
        """The Information window, when it is still there."""
        try:
            commands._info_dialog.close()
        except (AttributeError, RuntimeError):
            pass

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
        self.mo_close()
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
        self.mo_close()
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
        self.mo_close()
        if Gui.Control.activeDialog():
            motion_ui.shown["panel"].reject()
        self.wait = 300

    # ------------------------------------------------------------- BE
    def BE_STEPS(self):
        return [self.p_modeling, self.be_app, self.be_example, self.be_tool, self.be_joints, self.be_target, self.be_solution,
                self.be_far, self.be_first, self.be_second, self.be_check, self.be_solve, self.be_solved, self.be_graph,
                self.be_payload, self.be_heavier, self.be_workspace, self.be_urdf, self.bd_end]

    def be_flange(self):
        """The end of the flange's pin, measured on the part."""
        import Part
        edges = Part.getShape(App.ActiveDocument.getObject("Flange")).Edges
        pin = [e.Curve.Center for e in edges if isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - 8) < 1e-6]
        plate = [e.Curve.Center for e in edges if isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - 31.5) < 1e-6]
        return max(pin, key=lambda c: (c - plate[0]).Length)

    def be_app(self):
        self.tutorial = "BE: Teaching a six-axis robot arm (Motion, Robotics)"
        self.mo_app()

    def be_example(self):
        app = (getattr(self.shell, "current_app", None) or {}).get("id")
        _b, where = self.click_ribbon("Robot Arm")
        self.step("Application > Motion; open the six-axis arm", f"ribbon 'Application > Motion'; {where}",
                  DIFFERS if app == "motion" and App.ActiveDocument.getObject("Flange") else FAIL,
                  "seven aluminium parts and six Revolute joints with limits. NX has no robot commands in Motion; "
                  "its robotics is in other products, so this tutorial follows the arm, not a book")
        self.wait = 500

    def be_tool(self):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(App.ActiveDocument.Name, "Flange")
        _b, where = self.click_ribbon("Robot Tool", tab="Robotics")
        part = self.mo_field("Part").currentText()
        at = self.be_flange()
        for name, values in (("Point", tuple(at)), ("Direction", (1, 0, 0)), ("Side", (0, 0, -1))):
            for axis, value in zip("XYZ", values):
                self.mo_field(name + axis).setValue(value)
        self.mo_field("JointSpeed").setValue(120)
        self.mo_shot("BE_tool.png")
        how = self.mo_ok()
        self.step("Robot Tool: the end of the flange's pin, pointing along X; at most 120 degrees per second",
                  f"Flange selected; {where}; {how} = OK", SAME if part == "Flange" and motion_ui.current(quiet=True) else FAIL,
                  f"part {part}, point {tuple(round(v, 3) for v in at)} mm")
        self.wait = 300

    def be_joints(self):
        _b, where = self.click_ribbon("Robot Position", tab="Robotics")
        singular = self.mo_field("robotMessage").text()
        start = self.be_flange()
        self.mo_field("joint1").setValue(90)
        turned = self.be_flange()
        want = App.Rotation(App.Vector(0, 0, 1), 90).multVec(start)
        self.step("Robot Position: turn the first joint to 90 degrees", f"{where}; field J1",
                  SAME if (turned - want).Length < 1e-6 and "Singular" in singular else FAIL,
                  f"as drawn: {singular} At 90 degrees the pin is at {tuple(round(v, 3) for v in turned)} mm")
        self.wait = 300

    def be_target(self):
        for axis, value in zip(("X", "Y", "Z", "Roll", "Pitch", "Yaw"), (350, 300, 500, 180, 10, 30)):
            self.mo_field("tool" + axis).setValue(value)
        off = (self.be_flange() - App.Vector(350, 300, 500)).Length
        text = self.mo_field("robotMessage").text()
        self.mo_shot("BE_position.png")
        self.step("Type where the tool shall be: 350, 300, 500, roll 180, pitch 10, yaw 30", "fields of the Tool group",
                  SAME if off < 1e-6 and "solution(s)" in text else FAIL, f"{text} The pin, measured on the part, is {off:.1e} mm off")
        self.wait = 300

    def be_solution(self):
        box = self.mo_field("toolSolutions")
        rows = [box.itemText(k) for k in range(box.count())]
        far = 0.0
        for k in range(len(rows)):
            box.setCurrentIndex(k)
            box.activated.emit(k)
            far = max(far, (self.be_flange() - App.Vector(350, 300, 500)).Length)
        box.setCurrentIndex(0)
        box.activated.emit(0)
        self.step("The other ways to reach it", "Solution, each in turn", SAME if len(rows) > 1 and far < 1e-6 else FAIL,
                  f"{len(rows)} within the joint limits: {' | '.join(rows)}; the pin stays within {far:.1e} mm")
        self.wait = 300

    def be_far(self):
        self.mo_field("toolX").setValue(1500)
        text = self.mo_field("robotMessage").text()
        self.mo_field("toolX").setValue(350)
        self.step("A point too far away", "X = 1500, then 350 again", SAME if "Out of reach" in text else FAIL, text)
        self.wait = 300

    def be_first(self):
        self.mo_field("moveDuration").setValue(0)
        self.mo_field("moveAdd").click()
        text = self.mo_field("robotMessage").text()
        self.step("Add Move: point to point, as fast as the joints may", "Duration 0, Add Move",
                  SAME if text.startswith("Move 1: Point to Point") else FAIL, text)
        self.wait = 300

    def be_second(self):
        self.mo_field("toolY").setValue(-200)
        self.mo_field("moveMotion").setCurrentText("Straight Line")
        self.mo_field("moveDuration").setValue(1.5)
        self.mo_field("moveAdd").click()
        text = self.mo_field("robotMessage").text()
        motion_ui.shown["panel"].reject()
        self.step("Then 500 mm sideways in a straight line, in 1.5 s", "Y = -200, Straight Line, Duration 1.5, Add Move, Close",
                  SAME if text.startswith("Move 2: Straight Line") else FAIL, text)
        self.wait = 300

    def be_check(self):
        _b, where = self.click_ribbon("Check Moves", tab="Robotics")
        text = self.mo_information()
        self.step("Speeds and torques of both moves, before solving", where, SAME if "micrometres" in text else FAIL,
                  " ".join(text.split())[:900])
        self.mo_close()
        self.wait = 300

    def be_solve(self):
        self._bd_begin = time.monotonic()
        _b, self._bd_where = self.click_ribbon("Solve", tab="Robotics")
        self.mo_wait()
        self.wait = 300

    def be_torques(self):
        """(the solved driver torques, those of the arm's own equations)."""
        import numpy as np
        from . import robot_fc
        s, sim = self.mo_result(), motion_ui.current(quiet=True)
        found = motion_ui.results[App.ActiveDocument.Name, sim.Name]
        arm = robot_fc.robot(robot_fc.tool_of(sim), found.reading)
        paths = [s.mechanism.joints[i].driver["rz"] for i in arm.joints]
        q = [np.stack([p.sample(s.time, k) for p in paths], -1) for k in range(3)]
        return np.stack([s.drive(i) for i in arm.joints], -1), arm.torques(*q)

    def be_solved(self):
        import numpy as np
        if self.mo_result() is None:
            self.step("Solve", self._bd_where, FAIL, self.mo_information())
            return
        got, own = self.be_torques()
        self._be_peak = float(np.abs(got[:, 1]).max())
        off = float(np.abs(got - own).max())
        self.step("Solve", self._bd_where, SAME if off < 1e-8 * np.abs(own).max() else FAIL,
                  f"{time.monotonic() - self._bd_begin:.0f} s, mostly compiling. The simulated torques differ from the arm's "
                  f"own equations by {off:.1e} N m; the shoulder needs up to {self._be_peak:.4g} N m")
        self.mo_close()
        self.mo_field("animationSlider").setValue(len(self.mo_result()) - 1)
        self.mo_shot("BE_animation.png")
        motion_ui.shown["panel"].reject()
        self.wait = 300

    def be_graph(self):
        window = motion_ui.graph()
        QtWidgets.QApplication.processEvents()
        window.canvas.draw()
        try:
            window.grab().save(os.path.join(_out(), "BE_graph.png"))
        except Exception as e:
            self.info["BE_graph.png"] = str(e)
        curves = [line.get_label() for a in window.figure.axes for line in a.get_lines()]
        self.step("Graph: the torque of every joint", "ribbon 'Robotics > Moves > Graph'",
                  SAME if curves == [f"J{k} driver torque" for k in range(1, 7)] else FAIL, f"{', '.join(curves)}")
        window.close()
        self.wait = 300

    def be_payload(self):
        """A flange of 2 kg in place of its aluminium."""
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(App.ActiveDocument.Name, "Flange")
        _b, where = self.click_ribbon("Link")
        self.mo_field("Source").setCurrentText("Mass Properties")
        self.mo_field("Mass").setValue(2.0)
        for axis, value in zip("XYZ", tuple(self.be_flange())):
            self.mo_field("Center" + axis).setValue(value)
            self.mo_field("Inertia" + axis).setValue(2000)
        how = self.mo_ok()
        self._bd_begin = time.monotonic()
        _b, self._bd_where = self.click_ribbon("Solve", tab="Robotics")
        self.mo_wait()
        self._be_how = f"{where}, Mass Properties: 2 kg at the pin's end; {how} = OK; {self._bd_where}"
        self.wait = 300

    def be_heavier(self):
        import numpy as np
        if self.mo_result() is None:
            self.step("A payload of 2 kg at the tool, solved again", self._be_how, FAIL, self.mo_information())
            return
        got, own = self.be_torques()
        peak, off = float(np.abs(got[:, 1]).max()), float(np.abs(got - own).max())
        self.step("A payload of 2 kg at the tool, solved again", self._be_how,
                  SAME if peak > self._be_peak and off < 1e-8 * np.abs(own).max() else FAIL,
                  f"the shoulder now needs {peak:.4g} N m instead of {self._be_peak:.4g}; "
                  f"{time.monotonic() - self._bd_begin:.0f} s, because a new mass needs no new compilation")
        self.mo_close()
        motion_ui.shown["panel"].reject()
        self.wait = 300

    def be_workspace(self):
        _b, where = self.click_ribbon("Workspace", tab="Robotics")
        text = self.mo_information()
        self.mo_close()
        Gui.SendMsgToActiveView("ViewFit")
        self.mo_shot("BE_workspace.png")
        self.step("Where the tool can get", where, SAME if "20000 positions" in text else FAIL, " ".join(text.split())[:500])
        self.wait = 300

    def be_urdf(self):
        from . import motion_doc, robot_fc
        sim = motion_ui.current(quiet=True)
        path = os.path.join(_out(), "BE_arm.urdf")
        text = robot_fc.export_urdf(motion_doc.read(sim), path, robot_fc.tool_of(sim))
        self.step("The arm for other robot programs", "the file that 'Robotics > Exchange > Export URDF' writes",
                  SAME if os.path.isfile(path) and "7 mesh(es)" in text else FAIL, " ".join(text.split("\n\n")[1].split()))
        self.wait = 300
