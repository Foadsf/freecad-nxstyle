# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of the Motion application, called from smoke.py: the ribbon, the examples, the mechanism read from
the assembly, a refusal, and the Modelica model; where JModelica is installed, also what it compiles."""

import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import background, commands, jmodelica, motion_ui
from .qt import QtWidgets

WAIT_S = 240


def installed():
    try:
        return jmodelica.discover(motion_ui.home())
    except jmodelica.JModelicaError:
        return None


def click(smoke, command):
    from .smoke_user_setup import tab_buttons
    button = tab_buttons(smoke, "Home").get(command)
    if button is None or not button.isEnabled():
        return False
    button.click()
    QtWidgets.QApplication.processEvents()
    return True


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


def check(smoke):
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
    smoke.shot("11_motion_arm.png")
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
    smoke.shot("12_motion_fourbar.png")
    found = installed()
    smoke.motion_fmu = None
    if found is None:
        smoke.skip("an FMU compiled from the four-bar", "JModelica is not installed")
        return
    smoke.motion_fmu, smoke.motion_deadline = os.path.join(out, "fourbar.fmu"), time.monotonic() + WAIT_S
    motion_ui.write_fmu(model, smoke.motion_fmu, found)


def wait(smoke):
    """Until the compiler is done; never inside a step, FreeCAD must go on working meanwhile."""
    if background.busy() and time.monotonic() < smoke.motion_deadline:
        smoke.again(smoke.s_motion_wait, 500)


def result(smoke):
    if getattr(smoke, "motion_fmu", None):
        import zipfile
        text = information()
        ok = os.path.isfile(smoke.motion_fmu)
        names = zipfile.ZipFile(smoke.motion_fmu).namelist() if ok else []
        smoke.check("an FMU compiled from the four-bar, with FreeCAD usable meanwhile", "modelDescription.xml" in names and
                    any(n.startswith("binaries/") for n in names), text[:1500])
    close_all(smoke)
    if smoke.shell._app("motion"):
        smoke.shell.switch_application("modeling")
    if smoke.motion_before in App.listDocuments():
        App.setActiveDocument(smoke.motion_before)