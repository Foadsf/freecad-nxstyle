# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the Motion application, called from smoke.py: the ribbon, the examples, the mechanism read from
the assembly, a refusal, and the Modelica model; where JModelica is installed, also what it compiles."""

import math
import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, commands, jmodelica, motion_ui
from .qt import QtWidgets

WAIT_S = 600                              # Optimize took 188 s of the 240 s it had, and once more than that, on a locked PC


def installed():
    try:
        return jmodelica.discover(motion_ui.home())
    except jmodelica.JModelicaError:
        return None


def click(smoke, command, tab="Home"):
    """Click a command's button as a user does: FreeCAD enables it a second or so after a dialog closes or work ends."""
    from .smoke_user_setup import tab_buttons
    Gui.Command.update()
    end = time.monotonic() + 15
    while True:
        QtWidgets.QApplication.processEvents()
        button = tab_buttons(smoke, tab).get(command)
        if button is not None and button.isEnabled() or time.monotonic() > end:
            break
        time.sleep(0.02)
    if button is None or not button.isEnabled():
        names = Gui.Command.get(command)
        smoke.info[f"{command} could not be clicked"] = {
            "button": button is not None, "active": names.isActive() if names else None, "busy": background.busy(),
            "dialog": bool(Gui.Control.activeDialog()), "document": App.ActiveDocument and App.ActiveDocument.Name}
        return False
    button.click()
    QtWidgets.QApplication.processEvents()
    return True


def shot(smoke, name, widget=None):
    """A screenshot of what is there now, not of the view before the last change."""
    for _ in range(3):
        Gui.updateGui()
        QtWidgets.QApplication.processEvents()
        time.sleep(0.05)
    smoke.shot(name, widget)


def information():
    """What the Information window shows, or an empty string."""
    box = commands._info_dialog and commands._info_dialog.findChild(QtWidgets.QPlainTextEdit)
    return box.toPlainText() if box else ""


def close_all(smoke):
    for name in smoke.motion_docs:
        if name in App.listDocuments():
            App.closeDocument(name)
    if commands._info_dialog is not None:
        try:
            commands._info_dialog.close()
        except RuntimeError:
            pass


def start(smoke):
    smoke.motion_docs, smoke.motion_before = [], App.ActiveDocument and App.ActiveDocument.Name
    if smoke.shell._app("motion"):
        smoke.shell.switch_application("motion")


def check_examples(smoke):
    app = smoke.shell._app("motion")
    if not motion_ui.enabled():
        smoke.check("Motion off as asked", app is None and "NXStyle_MotionMechanism" not in Gui.listCommands(), app)
        return
    ribbon = smoke.shell.ribbon
    smoke.check("the Motion application is on the Application tab, with its own Home tab",
                app is not None and "Home" in ribbon.tab_names() and "Assemblies" in ribbon.tab_names(),
                ribbon.tab_names())
    out = os.environ["NXSTYLE_SMOKE_OUT"]
    ok = click(smoke, "NXStyle_MotionExampleArm")
    smoke.motion_docs.append(App.ActiveDocument.Name)
    click(smoke, "NXStyle_MotionMechanism")
    text = information()
    smoke.check("the robot arm example is read as a mechanism with 6 degrees of freedom", ok and "6 degree(s) of freedom"
                in text and "J6" in text and "from -350 to 350" in text, text[:1500])
    shot(smoke, "11_motion_arm.png")
    ok = click(smoke, "NXStyle_MotionExampleFourBar")
    doc = App.ActiveDocument
    smoke.motion_docs.append(doc.Name)
    click(smoke, "NXStyle_MotionMechanism")
    text = information()
    smoke.check("the four-bar example: 1 degree of freedom, a closed loop, 3 redundant constraints", ok
                and "1 degree(s) of freedom" in text and "3 redundant" in text and "7900 kg/m3" in text, text[:1500])
    body = doc.getObject("CouplerBar")
    kept = body.ShapeMaterial
    from .motion_examples import material
    body.ShapeMaterial = material("Default")
    click(smoke, "NXStyle_MotionMechanism")
    text = information()
    smoke.check("a part without a material is refused by its name", "Coupler" in text and "has no material" in text
                and "degree(s)" not in text, text)
    body.ShapeMaterial = kept
    model = motion_ui._model("Self-test")
    path = os.path.join(out, "fourbar.mo")
    if model:
        motion_ui.write_model(model, path)
    text = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
    smoke.check("the four-bar is written as a Modelica model", "Crank" in text and "Modelica.Mechanics.MultiBody" in text
                and f"end {model.name};" in text, text[:300])
    shot(smoke, "12_motion_fourbar.png")
    found = installed()
    smoke.motion_fmu = None
    if found is None:
        smoke.skip("an FMU compiled from the four-bar", "JModelica is not installed")
        return
    smoke.motion_fmu, smoke.motion_deadline = os.path.join(out, "fourbar.fmu"), time.monotonic() + WAIT_S
    motion_ui.write_fmu(model, smoke.motion_fmu, found)


def panel():
    """The Motion dialog that is open (FreeCAD does not hand back a Python panel)."""
    return motion_ui.shown.get("panel")


def field(name, kind=QtWidgets.QWidget):
    return panel().form.findChild(kind, name)


def ok():
    """The dialog's own OK button."""
    boxes = [b for b in Gui.getMainWindow().findChildren(QtWidgets.QDialogButtonBox) if b.isVisible()
             and b.button(QtWidgets.QDialogButtonBox.Ok)]
    boxes[0].button(QtWidgets.QDialogButtonBox.Ok).click()
    QtWidgets.QApplication.processEvents()
    return not Gui.Control.activeDialog()


def solution(smoke):
    """The whole flow through the buttons and dialogs: Solution, Driver on a joint picked in the tree, Solve."""
    if not getattr(smoke, "motion_fmu", None):
        return
    doc = App.getDocument(smoke.motion_docs[-1])
    App.setActiveDocument(doc.Name)
    Gui.Selection.clearSelection()
    click(smoke, "NXStyle_MotionSolution")
    field("duration").setValue(2.0)
    field("steps").setValue(200)
    made = ok()
    Gui.Selection.addSelection(doc.Name, "A")
    click(smoke, "NXStyle_MotionDriver")
    joint, unit = field("Joint").currentText(), field("Velocity").suffix()
    field("Velocity").setValue(360)
    shot(smoke, "13_motion_driver.png")
    made = ok() and made
    from . import motion_doc
    sims = motion_doc.simulations(doc)
    smoke.check("a Solution and a Driver on the selected joint, through their dialogs", made and joint == "A"
                and unit == " deg/s" and len(sims) == 1 and len(motion_doc.elements(sims[0])) == 1, (joint, unit))
    # refused in the dialog itself: a second, contradicting driver passes there and is refused at Solve
    second = motion_doc.create_element(sims[0], "Driver", "Extra", Joint=doc.getObject("D"), Velocity=10.0)
    click(smoke, "NXStyle_MotionSolve")
    text = information()
    smoke.check("more drivers than the mechanism has freedom are refused with the joint's name",
                not background.busy() and "driver on" in text and "1 degree(s) of freedom" in text, text)
    doc.removeObject(second.Name)
    smoke.motion_before_solve = {o.Name: o.Placement.copy() for o in doc.Objects if o.TypeId == "App::Link"}
    smoke.motion_deadline = time.monotonic() + WAIT_S
    click(smoke, "NXStyle_MotionSolve")


def animation(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    import math

    doc = App.getDocument(smoke.motion_docs[-1])
    text = information()
    shown = panel()
    smoke.check("Solve ends with a summary and the animation", "driver: up to" in text and "Not determined" in text
                and Gui.Control.activeDialog() and field("animationSlider") is not None, text[:1500])
    links = smoke.motion_before_solve
    crank = doc.getObject("Crank")
    angle = lambda: math.degrees((crank.Placement.Rotation.multiply(links["Crank"].Rotation.inverted())).Angle)
    field("animationSlider").setValue(25)                    # 0.25 s at 360 degrees a second
    quarter = angle()
    shot(smoke, "14_motion_animation.png")
    field("animationSpeed").setValue(10)
    field("animationPlay").setChecked(True)
    smoke.motion_playing = (shown, quarter, time.monotonic())


def played(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    doc = App.getDocument(smoke.motion_docs[-1])
    shown, quarter, _t = smoke.motion_playing
    end = shown.slider.value()
    smoke.check("the crank turns 90 degrees in a quarter of a second, and Play runs to the end", abs(quarter - 90) < 1e-4
                and end == 200 and not shown.play.isChecked(), (quarter, end))
    shown.slider.setValue(60)
    motion_ui.graph().close()                                # reads the assembly as it is drawn, with the animation open
    shown.slider.setValue(61)
    shown.keep.setChecked(True)
    shown.reject()
    kept = not doc.getObject("Crank").Placement.isSame(smoke.motion_before_solve["Crank"], 1e-3)
    click(smoke, "NXStyle_MotionRestore")
    same = all(doc.getObject(n).Placement.isSame(p, 1e-12) for n, p in smoke.motion_before_solve.items())
    smoke.check("the parts stay in a chosen position on request, and Restore Design Position brings them back exactly",
                kept and same and not Gui.Control.activeDialog(), (kept, same))
    window = motion_ui.graph()
    window.choose({"A driver torque", "D angle", "D velocity (angular)"})
    QtWidgets.QApplication.processEvents()
    window.canvas.draw()
    shot(smoke, "15_motion_graph.png", window)
    smoke.check("the graph shows the chosen quantities, one set of axes for each unit", len(window.figure.axes) == 3,
                [a.get_ylabel() for a in window.figure.axes])
    window.close()
    out = os.path.join(os.environ["NXSTYLE_SMOKE_OUT"], "fourbar.csv")
    motion_ui.result("Export Results").solution.write_csv(out)
    rows = open(out, encoding="utf-8-sig").read().splitlines()
    smoke.check("every quantity goes to a CSV file", len(rows) == 202 and "A driver torque [N m]" in rows[0], rows[0][:300])
    doc.getObject("Lengths").set("crank", "=55 mm")
    doc.recompute()
    stale = motion_ui.result("Graph") is None
    smoke.check("after a change of the parts the old result is no longer shown", stale and ("changed" in information() or
                                                                                        "open by" in information()),
                information())


def wait(smoke):
    """Until the compiler is done; never inside a step, FreeCAD must go on working meanwhile. Work that is still not
    done at the deadline is cancelled: only its own check fails, and its dialog does not open over later steps."""
    if not background.busy():
        return
    if time.monotonic() < smoke.motion_deadline:
        smoke.again(smoke.s_motion_wait, 500)
        return
    smoke.info["motion work cancelled at its deadline"] = [task.title for task in background.running]
    for task in list(background.running):
        task.stop()


def result(smoke):
    if getattr(smoke, "motion_fmu", None):
        import zipfile
        text = information()
        ok = os.path.isfile(smoke.motion_fmu)
        names = zipfile.ZipFile(smoke.motion_fmu).namelist() if ok else []
        smoke.check("an FMU compiled from the four-bar, with FreeCAD usable meanwhile", "modelDescription.xml" in names and
                    any(n.startswith("binaries/") for n in names), text[:1500])


ARM_TIP = (570.0, 0.0, 930.0)            # the end of the example arm's tool pin, mm


def robot(smoke):
    """The Robotics tab on the example arm: tool, inverse kinematics on the parts, two taught moves, the workspace."""
    if not motion_ui.enabled():
        return
    from . import motion_doc
    doc = App.getDocument(smoke.motion_docs[0])
    App.setActiveDocument(doc.Name)
    flange = doc.getObject("Flange")
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Flange")
    click(smoke, "NXStyle_RobotTool", "Robotics")
    chosen = field("Part").currentText()
    for name, values in (("Point", ARM_TIP), ("Direction", (1, 0, 0)), ("Side", (0, 0, -1))):
        for axis, value in zip("XYZ", values):
            field(name + axis).setValue(value)
    field("JointSpeed").setValue(120)
    made = ok()
    click(smoke, "NXStyle_RobotPosition", "Robotics")
    first = panel()
    drawn = "Singular position" in field("robotMessage").text()
    smoke.check("a Robot Tool on the selected flange; the drawn arm is reported as singular (its wrist is straight)",
                made and chosen == "Flange" and drawn, (made, chosen, field("robotMessage").text()))
    for axis, value in zip(("X", "Y", "Z", "Roll", "Pitch", "Yaw"), (350, 300, 500, 180, 10, 30)):
        field("tool" + axis).setValue(value)
    import Part
    pin = [e.Curve.Center for e in Part.getShape(flange).Edges if isinstance(e.Curve, Part.Circle)
           and abs(e.Curve.Radius - 8) < 1e-6]
    # Part.getShape gives a moved part's shape where it is: the arm's parts are no links
    off = min((c - App.Vector(350, 300, 500)).Length for c in pin)
    count = field("toolSolutions").count()
    smoke.check("the tool's position typed in: the arm's pin goes there, and every way to reach it is listed", off < 1e-6
                and count >= 2, (off, count, field("robotMessage").text()))
    shot(smoke, "16_robot_position.png")
    q = first.q.copy()
    field("toolX").setValue(2500)
    text = field("robotMessage").text()
    smoke.check("a point out of reach is said to be so, and the arm stays", "Out of reach" in text and (first.q == q).all(), text)
    field("toolX").setValue(350)
    field("robotReport").click()
    text = information()
    smoke.check("the report of a position: Jacobian, manipulability, holding torques", all(
        w in text for w in ("Jacobian", "Yoshikawa", "holding load", "Mass matrix")), text[:1500])
    field("moveAdd").click()
    one = field("robotMessage").text()
    field("toolY").setValue(-200)
    field("moveMotion").setCurrentText("Straight Line")
    field("moveDuration").setValue(1.5)
    field("moveAdd").click()
    two = field("robotMessage").text()
    first.reject()
    sim = motion_doc.simulations(doc)[-1]
    taught = [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == "RobotMove"]
    smoke.check("two moves taught, one after the other, and the arm back as drawn", len(taught) == 2
                and taught[1].Begin > 0.5 and abs(sim.Duration - taught[1].Begin - 1.5) < 1e-6
                and flange.Placement.isSame(App.Placement(), 1e-9), (one, two))
    click(smoke, "NXStyle_RobotMoves", "Robotics")
    text = information()
    smoke.check("Check Moves gives speeds and torques", "Move 1: Point to Point" in text and "micrometres" in text
                and "120 deg/s" in text, text[:1500])
    click(smoke, "NXStyle_RobotWorkspace", "Robotics")
    text = information()
    cloud = [o for o in doc.Objects if o.isDerivedFrom("Points::Feature")]
    smoke.check("the workspace as points", len(cloud) == 1 and cloud[0].Points.CountPoints == 20000
                and "Distance from the axis of J1" in text, text)
    Gui.SendMsgToActiveView("ViewFit")
    shot(smoke, "17_robot_workspace.png")
    cloud[0].Visibility = False
    from . import robot_fc
    path = os.path.join(os.environ["NXSTYLE_SMOKE_OUT"], "arm.urdf")
    text = robot_fc.export_urdf(motion_doc.read(sim), path, robot_fc.tool_of(sim))
    smoke.check("the arm as URDF with a mesh for each part", os.path.isfile(path) and "7 mesh(es)" in text, text)
    if installed() is None:
        smoke.skip("the taught moves solved", "JModelica is not installed")
        return
    smoke.motion_deadline = time.monotonic() + WAIT_S
    click(smoke, "NXStyle_MotionSolve", "Robotics")
    smoke.robot_solving = True


def robot_solved(smoke):
    if not getattr(smoke, "robot_solving", False):
        return
    import numpy as np
    from . import motion_doc, robot_fc
    doc = App.getDocument(smoke.motion_docs[0])
    sim = motion_doc.simulations(doc)[-1]
    found = motion_ui.results.get((doc.Name, sim.Name))
    if found is None:
        smoke.check("the taught moves solved by JModelica", False, information())
        return
    s = found.solution
    arm = robot_fc.robot(robot_fc.tool_of(sim), found.reading)
    paths = [s.mechanism.joints[i].driver["rz"] for i in arm.joints]
    q, qd, qdd = (np.stack([p.sample(s.time, k) for p in paths], -1) for k in range(3))
    tau, got = arm.torques(q, qd, qdd), np.stack([s.drive(i) for i in arm.joints], -1)
    off = np.abs(got - tau).max()
    smoke.check("the taught moves solved by JModelica: the torques of the arm's own equations", off < 1e-8 * np.abs(tau).max()
                and Gui.Control.activeDialog(), (off, np.abs(tau).max()))
    field("animationSlider").setValue(len(s) - 1)
    shot(smoke, "18_robot_animation.png")
    panel().reject()


def tolerance(smoke):
    """The Tolerances tab on the four-bar linkage: tolerances through their dialogs, then solve."""
    if not getattr(smoke, "motion_fmu", None):
        return
    doc = App.getDocument(smoke.motion_docs[-1])
    App.setActiveDocument(doc.Name)
    doc.getObject("Lengths").set("crank", "=60 mm")
    doc.recompute()
    doc.getObject("Assembly").solve()
    made = []
    for one, two in (("A", "B"), ("B", "C"), ("D", "C"), ("A", "D")):
        Gui.Selection.clearSelection()
        for name in (one, two):
            Gui.Selection.addSelection(doc.Name, name)
        click(smoke, "NXStyle_MotionLengthTolerance", "Tolerances")
        made.append((field("Joint").currentText(), field("Joint2").currentText()) == (one, two))
        field("Plus").setValue(0.05)
        field("Minus").setValue(0.05)
        made.append(ok())
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "D")
    click(smoke, "NXStyle_MotionAccuracyRequirement", "Tolerances")
    unit = field("LargestError").suffix()
    field("LargestError").setValue(0.08)
    field("Position").setCurrentText("Over the Motion")
    shot(smoke, "19_accuracy_requirement.png")
    made.append(ok())
    smoke.check("length tolerances between the selected joints and an accuracy requirement, through their dialogs",
                all(made) and unit == " deg", (made, unit))
    smoke.motion_deadline = time.monotonic() + WAIT_S
    click(smoke, "NXStyle_MotionSolve")


def tolerance_run(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    if Gui.Control.activeDialog():
        panel().reject()
    from . import tolerance_ui
    click(smoke, "NXStyle_MotionAccuracy", "Tolerances")
    text = information()
    windows = [w for w in QtWidgets.QApplication.topLevelWidgets() if isinstance(w, tolerance_ui.AccuracyWindow)
               and w.isVisible()]
    # the largest error of the rocker's angle that 0.05 mm on each length can cause, from the triangles
    smoke.check("the accuracy over the motion: the worst position's stack-up, Monte Carlo and shares", len(windows) == 1
                and "0.0993 deg" in text and "Monte Carlo: 100000" in text and "Rocker" in text, text[-1500:])
    if windows:
        windows[0].canvas.draw()
        shot(smoke, "20_accuracy.png", windows[0])
        windows[0].close()
    smoke.motion_deadline = time.monotonic() + WAIT_S
    click(smoke, "NXStyle_MotionClearance", "Tolerances")


def tolerance_clear(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    text = information()
    table = field("motionClearance", QtWidgets.QTableWidget) if Gui.Control.activeDialog() else None
    smoke.check("the clearance between the bars over the motion", table is not None and table.rowCount() == 6
                and "6 pair(s), 201 positions" in text, text[:1200])
    if table is not None:
        table.setCurrentCell(0, 0)
        shot(smoke, "21_motion_clearance.png")
        panel().reject()


def optimize(smoke):
    """The Optimization tab on the solved linkage: the shortest crank that still swings the rocker 50 degrees."""
    if not getattr(smoke, "motion_fmu", None):
        return
    doc = App.getDocument(smoke.motion_docs[-1])
    App.setActiveDocument(doc.Name)
    doc.getObject("Lengths").set("crank", "=60 mm")
    doc.recompute()
    doc.getObject("Assembly").solve()
    Gui.Selection.clearSelection()
    made = []
    click(smoke, "NXStyle_DesignVariable", "Optimization")
    w = field("Parameter")
    w.setCurrentIndex(w.findData("Lengths.crank"))
    made += [field("Lower").value() == 30.0, field("Upper").value() == 90.0, field("Lower").suffix() == " mm"]
    field("Lower").setValue(40)
    field("Upper").setValue(80)
    shot(smoke, "22_variable.png")
    made.append(ok())
    click(smoke, "NXStyle_DesignGoal", "Optimization")
    made += [field("Quantity").currentText() == "Mass", not field("Limit").isVisible(), ok()]
    click(smoke, "NXStyle_DesignGoal", "Optimization")
    field("Aim").setCurrentText("At Least")
    field("Quantity").setCurrentText("Motion Result")
    w = field("Result")
    w.setCurrentIndex(w.findData("D angle"))
    field("Measure").setCurrentText("Range")
    field("Limit").setValue(50)
    made += [field("Limit").suffix() == " deg", ok()]
    smoke.check("a variable and two goals through their dialogs", all(made), made)
    click(smoke, "NXStyle_Optimize", "Optimization")
    text = field("optimizeSummary", QtWidgets.QLabel).text()
    shot(smoke, "23_optimize.png")
    smoke.check("Optimize says what it will do", "Lengths.crank: 40 to 80 mm, now 60" in text
                and "At Least 50 deg: D angle, range" in text, text)
    smoke.motion_before_cells = doc.getObject("Lengths").getContents("B2")
    smoke.motion_deadline = time.monotonic() + WAIT_S
    ok()


def optimize_found(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    doc, dialog = App.getDocument(smoke.motion_docs[-1]), panel() if Gui.Control.activeDialog() else None
    result = getattr(dialog, "result", None)
    if not hasattr(result, "best"):
        smoke.check("the shortest crank for a swing of 50 degrees", False, information())
        return

    def swing(a, b=180.0, c=150.0, r=120.0):
        ends = [math.acos((b * b + r * r - x * x) / (2 * b * r)) for x in (c + a, c - a)]
        return math.degrees(ends[0] - ends[1])
    low, high = 40.0, 60.0
    for _ in range(50):
        middle = (low + high) / 2
        low, high = (middle, high) if swing(middle) < 50 else (low, middle)
    shot(smoke, "24_best_design.png")
    crank = result.best.x[0]
    smoke.check("the shortest crank for a swing of 50 degrees, as from the linkage's triangles", abs(crank - low) < 0.02
                and doc.getObject("Lengths").getContents("B2") == smoke.motion_before_cells, (crank, low, len(result.history)))
    ok()
    now = float(doc.getObject("Lengths").get("crank"))
    smoke.check("OK takes the best design over", abs(now - crank) < 1e-9, now)
    doc.undo()
    doc.recompute()
    smoke.check("and Undo brings the old one back", doc.getObject("Lengths").getContents("B2") == smoke.motion_before_cells,
                doc.getObject("Lengths").getContents("B2"))
    smoke.motion_deadline = time.monotonic() + WAIT_S
    click(smoke, "NXStyle_MotionSolve")


def optimize_swept(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    if Gui.Control.activeDialog():
        panel().reject()
    doc = App.getDocument(smoke.motion_docs[-1])
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Crank")
    click(smoke, "NXStyle_SweptVolume", "Optimization")
    field("sweptPositions").setValue(8)
    field("sweptClaim").setChecked(True)
    smoke.motion_deadline = time.monotonic() + WAIT_S
    ok()


def optimize_claims(smoke):
    if not getattr(smoke, "motion_fmu", None):
        return
    from . import claims
    doc = App.getDocument(smoke.motion_docs[-1])
    swept, found = doc.getObject("SweptVolume"), claims.claims(doc)
    full = math.pi * (70 ** 2 - 4 ** 2) * 8                  # the disc that the crank's end reaches
    smoke.check("the crank's swept volume, reserved as a Volume Claim", swept is not None and len(found) == 1
                and 0.4 * full < swept.Shape.Volume < full and found[0].Members == [doc.getObject("Crank")], information()[:600])
    shot(smoke, "25_swept_volume.png")
    done = []
    from . import background, optimize_ui
    optimize_ui.claims_over_motion(done.append)
    end = time.monotonic() + 120
    while background.busy() and time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    smoke.check("the other bars stay out of it during the whole motion", bool(done) and not any(c.violated for c in done[0]),
                information()[:900])


def end(smoke):
    close_all(smoke)
    if smoke.shell._app("motion"):
        smoke.shell.switch_application("modeling")
    if smoke.motion_before in App.listDocuments():
        App.setActiveDocument(smoke.motion_before)
