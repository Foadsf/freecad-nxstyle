# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motion tutorials, on JModelica (our designs, not from a book):

  BD  a crank-rocker linkage: read as a mechanism, driven, solved, animated, plotted and exported; then a longer
      crank from the spreadsheet, solved again; the rocker's swing compared with the triangle it follows from
  BE  a six-axis arm: its tool, a position typed in and every way to reach it, two taught moves, their torques
      solved, a payload added and solved again, the workspace and a URDF file
  BF  the linkage's accuracy: tolerances on its lengths and play in a pin, the rocker's error over the motion against
      the triangles, which tolerance to tighten, then the clearance to a post over the motion
  BG  the lightest linkage whose rocker swings 75 degrees, against the triangles; then in steps of 5 mm; the space
      its crank sweeps, reserved as a Volume Claim and checked over the motion
"""

import math
import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, commands, motion_ui
from .qt import QtCore, QtWidgets

SAME, DIFFERS, FAIL = "same", "differs", "FAILED"


def _out():
    return os.environ.get("NXSTYLE_TUTORIAL_OUT", "")


def swing(crank, coupler, rocker, base):
    """The angle a crank-rocker's rocker swings through: its ends are where crank and coupler line up."""
    ends = [math.acos((base ** 2 + rocker ** 2 - (coupler + s * crank) ** 2) / (2 * base * rocker)) for s in (1, -1)]
    return math.degrees(ends[0] - ends[1])


def rocker_angle(angle, crank=60.0, coupler=150.0, rocker=120.0, base=180.0):
    """The rocker's angle to the base, from the two triangles that crank, coupler, rocker and base make."""
    x, y = crank * math.cos(angle) - base, crank * math.sin(angle)
    d = math.hypot(x, y)
    return math.atan2(y, x) - math.acos((d * d + rocker ** 2 - coupler ** 2) / (2 * d * rocker))


def rocker_error(angle, tolerance, play):
    """The most the rocker's angle can be off, degrees: ``tolerance`` {length: +-mm}, ``play`` in the crank's far pin."""
    size = dict(crank=60.0, coupler=150.0, rocker=120.0, base=180.0)
    slope = {n: abs(rocker_angle(angle, **{n: v + 1e-4}) - rocker_angle(angle, **{n: v - 1e-4})) / 2e-4
             for n, v in size.items()}
    # a pin that moves along the coupler acts as a coupler of another length
    return math.degrees(sum(slope[n] * t for n, t in tolerance.items()) + slope["coupler"] * play / 2)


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
        self.result_picture("BE_workspace-part.png")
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

    # ------------------------------------------------------------- BF
    def BF_STEPS(self):
        return [self.p_modeling, self.bf_app, self.bf_example, self.bf_lengths, self.bf_play, self.bf_requirement,
                self.bf_solve, self.bf_accuracy, self.bf_tighter, self.bf_post, self.bf_clearance, self.bf_shown,
                self.bf_zone, self.bf_near, self.bd_end]

    def bf_app(self):
        self.tutorial = "BF: How accurate is a linkage? (Motion, Tolerances)"
        self.mo_app()

    def bf_example(self):
        app = (getattr(self.shell, "current_app", None) or {}).get("id")
        _b, where = self.click_ribbon("Four-Bar Linkage")
        self.click_ribbon("Solution")
        self.mo_field("duration").setValue(1.0)
        self.mo_field("steps").setValue(360)
        self.mo_ok()
        self.bf_select("A")
        self.click_ribbon("Driver")
        self.mo_field("Velocity").setValue(360)
        self.mo_ok()
        sim = motion_ui.current(quiet=True)
        self.step("The crank-rocker linkage with one turn of the crank in 1 s", f"{where}; Solution, Driver as in tutorial BD",
                  SAME if app == "motion" and sim and len(sim.Group) == 1 else FAIL, "base 180, crank 60, coupler 150, rocker 120")
        self.wait = 300

    def bf_select(self, *names):
        Gui.Selection.clearSelection()
        for name in names:
            Gui.Selection.addSelection(App.ActiveDocument.Name, name)

    def bf_lengths(self):
        ok, where = True, ""
        for one, two in (("A", "B"), ("B", "C"), ("D", "C"), ("A", "D")):
            self.bf_select(one, two)
            _b, where = self.click_ribbon("Length Tolerance", tab="Tolerances")
            ok = ok and (self.mo_field("Joint").currentText(), self.mo_field("Joint2").currentText()) == (one, two)
            self.mo_field("Plus").setValue(0.05)
            self.mo_field("Minus").setValue(0.05)
            how = self.mo_ok()
        self.step("Each bar's length between its pins: ±0.05", f"two joints selected; {where}; {how} = OK; four times",
                  SAME if ok else FAIL, "crank A to B, coupler B to C, rocker D to C, base A to D")
        self.wait = 300

    def bf_play(self):
        self.bf_select("B")
        _b, where = self.click_ribbon("Joint Tolerance", tab="Tolerances")
        self.mo_field("Clearance").setValue(0.04)
        self.mo_shot("BF_play.png")
        how = self.mo_ok()
        self.step("Play in the crank's far pin: at most 0.04", f"joint B selected; {where}; {how} = OK", SAME,
                  "the largest hole less the smallest pin; a fit in the parts' PMI would give it by itself")
        self.wait = 300

    def bf_requirement(self):
        self.bf_select("D")
        _b, where = self.click_ribbon("Accuracy Requirement", tab="Tolerances")
        quantity, unit = self.mo_field("Quantity").currentText(), self.mo_field("LargestError").suffix()
        self.mo_field("LargestError").setValue(0.1)
        self.mo_field("Position").setCurrentText("Over the Motion")
        how = self.mo_ok()
        self.step("The rocker's angle must be right within 0.1 degrees, over the whole motion",
                  f"joint D selected; {where}; {how} = OK", SAME if quantity == "Joint" and unit == " deg" else FAIL,
                  f"accuracy of: {quantity}, in{unit}")
        self.wait = 300

    def bf_solve(self):
        _b, self._bd_where = self.click_ribbon("Solve", tab="Home")
        self.mo_wait()
        done = self.mo_result() is not None
        if done:
            motion_ui.shown["panel"].reject()
        self.step("Solve the motion", self._bd_where, SAME if done else FAIL, "" if done else self.mo_information())
        self.mo_close()
        self.wait = 300

    def bf_analyse(self, picture=None):
        """The largest error that the analysis gives, degrees, and its text."""
        from . import tolerance_ui
        Gui.Selection.clearSelection()
        _b, self._bf_where = self.click_ribbon("Accuracy Analysis", tab="Tolerances")
        window = next((w for w in QtWidgets.QApplication.topLevelWidgets()
                       if isinstance(w, tolerance_ui.AccuracyWindow) and w.isVisible()), None)
        text = self.mo_information()
        self.mo_close()
        if window is None:
            return None, text
        window.canvas.draw()
        if picture:
            window.grab().save(os.path.join(_out(), picture))
        outcome = window.outcomes[0]
        window.close()
        return outcome, text

    def bf_exact(self, **tolerance):
        """The largest error over a turn, from the triangles, at the positions the analysis looks at."""
        import numpy as np
        s = self.mo_result()
        ks = np.unique(np.linspace(0, len(s) - 1, 60).astype(int))
        sizes = {"crank": 0.05, "coupler": 0.05, "rocker": 0.05, "base": 0.05, **tolerance}
        return max(rocker_error(math.radians(60) + 2 * math.pi * s.time[k], sizes, 0.04) for k in ks)

    def bf_accuracy(self):
        outcome, text = self.bf_analyse("BF_accuracy.png")
        if outcome is None:
            self.step("Accuracy Analysis", self._bf_where, FAIL, text)
            return
        a = outcome.accuracy
        found, exact = a.worst * outcome.scale, self.bf_exact()
        self._bf_first = found
        lines = [x.strip() for x in text.splitlines() if "exceed" in x or "99.73 %" in x or "Over the motion" in x]
        self.step("Accuracy Analysis: worst case, RSS, Monte Carlo", self._bf_where,
                  SAME if abs(found - exact) < 1e-4 else FAIL,
                  f"at worst {found:.4f} degrees at {outcome.time:.3f} s; the triangles give {exact:.4f}. " + " ".join(lines))
        self.wait = 300

    def bf_tighter(self):
        import numpy as np
        from . import tolerance_fc
        sim = motion_ui.current(quiet=True)
        outcome, _text = self.bf_analyse()
        names = [d.name for d in outcome.accuracy.study.deviations]
        most = names[int(np.argmax(outcome.accuracy.effects))]
        lengths = tolerance_fc.elements(sim, "LengthTolerance")
        which = {"Ground: A to D": ("base", 3), "Rocker: D to C": ("rocker", 2), "Coupler: B to C": ("coupler", 1),
                 "Crank: A to B": ("crank", 0)}
        name, k = which.get(most, ("", 0))
        lengths[k].Plus = lengths[k].Minus = 0.02
        outcome, text = self.bf_analyse()
        found, exact = outcome.accuracy.worst * outcome.scale, self.bf_exact(**{name: 0.02})
        self.step("Tighten the length that matters most to ±0.02, and look again", f"{most}: Upper deviation, Below nominal; "
                  f"{self._bf_where}", SAME if abs(found - exact) < 1e-4 and found < self._bf_first else FAIL,
                  f"{most} had the largest effect there. At worst now {found:.4f} degrees instead of {self._bf_first:.4f}; the "
                  f"triangles give {exact:.4f}. " + " ".join(x for x in text.splitlines() if x.startswith("Largest error")))
        self.wait = 300

    def bf_post(self):
        import Part
        from . import motion_examples
        doc, asm = App.ActiveDocument, App.ActiveDocument.getObject("Assembly")
        turn = math.radians(200)
        post = asm.newObject("Part::Feature", "Post")
        post.Shape = Part.makeCylinder(3, 40, App.Vector(75 * math.cos(turn), 15, 75 * math.sin(turn)), App.Vector(0, -1, 0))
        post.ShapeMaterial = motion_examples.material("Steel-Generic")
        motion_examples.ground(asm, post)
        doc.recompute()
        _b, where = self.click_ribbon("Solve", tab="Home")
        self.mo_wait()
        done = self.mo_result() is not None and Gui.Control.activeDialog()
        if done:
            motion_ui.shown["panel"].reject()
        self.mo_close()
        self.step("A post of 6 mm beside the crank, 75 from its axis, fixed to the ground; solved again",
                  f"a cylinder in the assembly, Fix; {where}", SAME if done else FAIL, "the bars' motion is the same")
        self.wait = 300

    def bf_rows(self):
        Gui.Selection.clearSelection()
        _b, self._bf_where = self.click_ribbon("Clearance over Motion", tab="Tolerances")
        self.mo_wait()

    def bf_pair(self, rows, *names):
        return next((k, p) for k, p in enumerate(rows) if {p.a.Label, p.b.Label} == set(names))

    def bf_clearance(self):
        self.bf_rows()
        self.wait = 300

    def bf_shown(self):
        rows = motion_ui.shown["panel"].rows
        k, p = self.bf_pair(rows, "Crank", "Post")
        # the crank's round end turns on a circle of 60 + 10; the post's own reaches to 75 - 3
        exact = 75 - 3 - 70
        table = self.mo_field("motionClearance")
        table.setCurrentCell(k, 0)
        self.mo_shot("BF_clearance.png")
        s = self.mo_result()
        text = " ".join(self.mo_information().split("\n\n")[-1].split())
        self.step("Clearance over Motion, and the pair Crank, Post", f"{self._bf_where}; the row of the pair",
                  SAME if abs(p.distance - exact) < 1e-3 and not any(x.worse for x in rows) else FAIL,
                  f"{len(rows)} pairs. Crank and post come within {p.distance:.3f} mm at {s.time[p.at]:.3f} s; between the "
                  f"circles it is {exact:g}. {text}")
        motion_ui.shown["panel"].reject()
        self.mo_close()
        self.wait = 300

    def bf_zone(self):
        from . import clearance
        doc = App.ActiveDocument
        clearance.create(doc, [doc.getObject(n) for n in ("Crank", "Coupler", "Rocker")], [doc.getObject("Post")], 5.0,
                         "Around the post")
        self.bf_rows()
        self.wait = 300

    def bf_near(self):
        rows = motion_ui.shown["panel"].rows
        _k, p = self.bf_pair(rows, "Crank", "Post")
        s = self.mo_result()
        self.step("The same with a Clearance Set: the three moving bars against the post, zone 5 mm",
                  f"a Clearance Set as Assemblies > Assembly Clearance makes it; {self._bf_where}",
                  SAME if len(rows) == 3 and p.kind == "soft" and p.worse else FAIL,
                  f"{len(rows)} pairs; the crank is inside the zone from {s.time[p.first]:.3f} s on: {p.kind} interference")
        motion_ui.shown["panel"].reject()
        self.wait = 300

    # ------------------------------------------------------------- BG
    def BG_STEPS(self):
        return [self.p_modeling, self.bg_app, self.bf_example, self.bg_variables, self.bg_goals, self.bg_optimize,
                self.bg_found, self.bg_steps, self.bg_rounded, self.bg_solve, self.bg_sweep, self.bg_swept, self.bg_claims,
                self.bd_end]

    def bg_app(self):
        self.tutorial = "BG: The lightest linkage for a swing (Motion, Optimization)"
        self.mo_app()

    def bg_choose(self, name, text):
        """Choose an entry of a list that can be searched, by how it begins."""
        w = self.mo_field(name)
        w.setCurrentIndex(next((k for k in range(w.count()) if w.itemText(k).startswith(text)), -1))
        return w.currentText()

    def bg_variables(self):
        shown, how = [], ""
        for name, low, high in (("crank", 40, 90), ("coupler", 100, 200), ("rocker", 80, 160)):
            Gui.Selection.clearSelection()
            _b, where = self.click_ribbon("Variable", tab="Optimization")
            shown.append(self.bg_choose("Parameter", f"Lengths.{name}"))
            self.mo_field("Lower").setValue(low)
            self.mo_field("Upper").setValue(high)
            if name == "crank":
                self.mo_shot("BG_variable.png")
            how = self.mo_ok()
        made = [o for o in motion_ui.current(quiet=True).Group if o.Name.startswith("MotionDesignVariable")]
        self.step("What may change: crank 40 to 90, coupler 100 to 200, rocker 80 to 160 mm",
                  f"{where}; Parameter, Lower and Upper limit; {how} = OK; three times", SAME if len(made) == 3 else FAIL,
                  "; ".join(shown))
        self.wait = 300

    def bg_goals(self):
        ok = True
        for aim, quantity, result, measure, limit in (
                ("Minimize", "Mass", "", "", None), ("At Least", "Motion Result", "D angle [", "Range", 75.0),
                ("At Most", "Motion Result", "C angle [", "Largest", -40.0),
                ("At Least", "Motion Result", "C angle [", "Smallest", -140.0)):
            Gui.Selection.clearSelection()
            _b, where = self.click_ribbon("Goal", tab="Optimization")
            self.mo_field("Aim").setCurrentText(aim)
            self.mo_field("Quantity").setCurrentText(quantity)
            if result:
                ok = ok and self.bg_choose("Result", result).startswith(result)
                self.mo_field("Measure").setCurrentText(measure)
                self.mo_field("Limit").setValue(limit)
                ok = ok and self.mo_field("Limit").suffix() == " deg"
            if measure == "Range":
                self.mo_shot("BG_goal.png")
            how = self.mo_ok()
        made = [o.Label for o in motion_ui.current(quiet=True).Group if o.Name.startswith("MotionDesignGoal")]
        self.step("The goal: the least mass, with a swing of 75 degrees at least and 40 to 140 degrees between coupler and "
                  "rocker", f"{where}; {how} = OK; four times", SAME if ok and len(made) == 4 else FAIL, "; ".join(made))
        self.wait = 300

    def bg_exact(self):
        """The lightest linkage from its triangles: the rocker at its lower limit, 140 degrees between coupler and rocker
        where the crank points away from the rocker's pin, and a swing of 75."""
        rocker, base, c140 = 80.0, 180.0, math.cos(math.radians(140))
        coupler = lambda crank: rocker * c140 + math.sqrt((base + crank) ** 2 - (rocker ** 2) * (1 - c140 * c140))
        low, high = 40.0, 60.0
        for _ in range(60):
            crank = (low + high) / 2
            low, high = (crank, high) if swing(crank, coupler(crank), rocker, base) < 75 else (low, crank)
        return crank, coupler(crank), rocker

    def bg_search(self):
        Gui.Selection.clearSelection()
        _b, self._bg_where = self.click_ribbon("Optimize", tab="Optimization")
        self._bg_begin = time.monotonic()
        self.modals.handler = lambda w: w.objectName() == "NXBackgroundTask"      # the search's own window stays open
        self.mo_ok()
        self.mo_wait(1500)
        self.modals.handler = None

    def bg_optimize(self):
        self.bg_search()
        self.wait = 500

    def bg_found(self):
        exact, panel = self.bg_exact(), motion_ui.shown.get("panel")
        result = getattr(panel, "result", None)
        if not hasattr(result, "best"):
            self.step("Optimize", self._bg_where, FAIL, self.mo_information())
            return
        best = result.best
        self.mo_shot("BG_best.png")
        off = max(abs(a - b) for a, b in zip(best.x, exact))
        self.step("Optimize", f"{self._bg_where}; OK", SAME if best.feasible and off < 0.05 else FAIL,
                  f"crank {best.x[0]:.2f}, coupler {best.x[1]:.2f}, rocker {best.x[2]:.2f}; the triangles give "
                  f"{exact[0]:.2f}, {exact[1]:.2f}, {exact[2]:.2f}. The moving bars weigh {best.values[0]:.4f} instead of "
                  f"{result.first.values[0]:.4f} kg. {len(result.history)} designs in "
                  f"{time.monotonic() - self._bg_begin:.0f} s")
        panel.reject()                                       # look at sizes there are, before the model is changed
        self.mo_close()
        self.wait = 300

    def bg_steps(self):
        for o in motion_ui.current(quiet=True).Group:
            if o.Name.startswith("MotionDesignVariable"):
                o.Step = 5.0
        self.bg_search()
        self.wait = 500

    def bg_rounded(self):
        import itertools
        fits = []
        for a, c, r in itertools.product(range(40, 91, 5), range(100, 201, 5), range(80, 161, 5)):
            s = sorted((a, c, r, 180))
            if a == s[0] < s[1] and s[0] + s[3] < s[1] + s[2] and swing(a, c, r, 180) >= 75:
                small, large = (math.degrees(math.acos((c * c + r * r - d * d) / (2 * c * r))) for d in (180 - a, 180 + a))
                if small >= 40 and large <= 140:
                    fits.append((a + c + r, (a, c, r)))
        exact, panel = min(fits)[1], motion_ui.shown.get("panel")
        result = getattr(panel, "result", None)
        if not hasattr(result, "best"):
            self.step("Optimize in steps", self._bg_where, FAIL, self.mo_information())
            return
        how = self.mo_ok()
        self.mo_close()
        sheet = App.ActiveDocument.getObject("Lengths")
        cells = [sheet.getContents(f"B{k}") for k in (2, 3, 4)]
        self.step("The same in multiples of 5 mm, and take it over", f"Multiples of: 5 in each Variable; {self._bg_where}; OK; "
                  f"{how} = OK", SAME if tuple(result.best.x) == exact and cells == [f"={x} mm" for x in exact] else FAIL,
                  f"crank, coupler, rocker {', '.join(f'{x:g}' for x in result.best.x)}; the lightest of all {len(fits)} "
                  f"combinations that fit is {', '.join(map(str, exact))}. The spreadsheet now has {', '.join(cells)}")
        self.wait = 300

    def bg_solve(self):
        _b, where = self.click_ribbon("Solve", tab="Home")
        self.mo_wait()
        s = self.mo_result()
        if s is None or not Gui.Control.activeDialog():
            self.step("Solve the new linkage", where, FAIL, self.mo_information())
            return
        motion_ui.shown["panel"].reject()
        self.mo_close()
        angle = [math.degrees(x) for x in s.coordinate(3)]
        found, exact = max(angle) - min(angle), swing(50, 165, 80, 180)
        self.step("Solve the new linkage", where, SAME if abs(found - exact) < 0.01 else FAIL,
                  f"the rocker swings {found:.3f} degrees; the triangles give {exact:.3f}")
        self.wait = 300

    def bg_sweep(self):
        self.bf_select("Crank")
        _b, self._bg_where = self.click_ribbon("Swept Volume", tab="Optimization")
        self._bg_checked = self.mo_field("sweptParts").item(0).checkState() == QtCore.Qt.Checked
        self.mo_field("sweptClaim").setChecked(True)
        self.mo_shot("BG_sweep.png")
        self._bg_how = self.mo_ok()
        self.mo_wait(900)
        self.wait = 500

    def bg_swept(self):
        from . import claims
        doc = App.ActiveDocument
        o, found = doc.getObject("SweptVolume"), claims.claims(doc)
        full = math.pi * (60 ** 2 - 4 ** 2) * 8              # a disc with the hole on the axis
        Gui.Selection.clearSelection()
        self.mo_shot("BG_swept.png")
        ok = o is not None and 0.9 * full < o.Shape.Volume < full and len(found) == 1 and self._bg_checked
        self.step("The space that the crank passes through, reserved for it", f"the crank selected; {self._bg_where}; Reserve it "
                  f"as a Volume Claim; {self._bg_how} = OK", SAME if ok else FAIL,
                  f"{o.Shape.Volume:.0f} mm3; a full disc of the crank's reach has {full:.0f}. " if o is not None else "none")
        self.mo_close()
        self.wait = 300

    def bg_claims(self):
        _b, where = self.click_ribbon("Claims over Motion", tab="Optimization")
        self.mo_wait()
        text = self.mo_information()
        rocker = next((line.split() for line in text.splitlines() if line.startswith("Rocker")), [])
        room = float(rocker[-3]) if rocker else 0.0
        # the rocker's end is a circle of 10 around its pin, which comes within coupler less crank of the crank's axis
        least = 165 - 50 - 10 - 60
        self.step("Does any other part come into that space, at any time?", where,
                  SAME if "Every part keeps to the claims" in text and least - 0.02 < room < least + 1.5 else FAIL,
                  f"No. The rocker stays {room:.2f} mm away; from the circles that is {least} mm to the full disc")
        self.mo_close()
        self.wait = 300
