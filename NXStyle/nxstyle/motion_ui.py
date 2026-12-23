# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's commands (NX Motion's role): FreeCAD's assembly as a mechanism, JModelica as the
solver. The mechanism is read in motion_fc, the model written in motion_modelica."""

import os

import FreeCAD as App
import FreeCADGui as Gui

from . import background, config, jmodelica
from .qt import QtWidgets


def enabled():
    return config.get().get("motion", "jmodelica") == "jmodelica" and os.environ.get("NXSTYLE_MOTION", "1") != "0"


def home():
    """The setting jmodelica_home: a JModelica of the user's own, or an empty string."""
    return config.get().get("jmodelica_home", "") or ""


def tell(text):
    from .commands import show_information
    return show_information(text)


def icon(name):
    return config.resource("icons", f"motion_{name}.svg")


def attempt(title, action):
    """Run ``action``; a refusal is shown in the Information window. Returns its result, or None."""
    from .motion_core import MotionError
    try:
        return action()
    except (MotionError, jmodelica.JModelicaError) as e:
        tell(f"{title}\n\n{e}")
        return None


def read(title="Motion"):
    """(assembly, Reading) of the active assembly, or None when it was refused (and shown)."""
    from . import motion_fc

    def action():
        asm = motion_fc.find_assembly()
        return asm, motion_fc.read(asm)
    return attempt(title, action)


def compiler(title):
    """The JModelica to compile with, or None after saying how to get one."""
    return attempt(title, lambda: jmodelica.require(home()))


def ask_file(title, name, kind):
    folder = os.path.dirname(App.ActiveDocument.FileName) if App.ActiveDocument.FileName else os.path.expanduser("~")
    path, _f = QtWidgets.QFileDialog.getSaveFileName(Gui.getMainWindow(), title, os.path.join(folder, name), kind)
    return path


class Command:
    """A ribbon command: ``needs`` is "nothing", "document" or "idle" (also no dialog open and nothing running)."""

    def __init__(self, text, tip, picture, action, needs="document"):
        self.text, self.tip, self.picture, self.action, self.needs = text, tip, picture, action, needs

    def GetResources(self):
        return {"MenuText": self.text, "ToolTip": self.tip, "Pixmap": icon(self.picture)}

    def IsActive(self):
        if self.needs == "nothing":
            return not background.busy()
        if App.ActiveDocument is None:
            return False
        return self.needs == "document" or not (background.busy() or Gui.Control.activeDialog())

    def Activated(self):
        self.action()


# ------------------------------------------------------------------ setup
class SetupDialog(QtWidgets.QDialog):
    """Which JModelica is used, and installing the pinned one."""

    def __init__(self):
        super().__init__(Gui.getMainWindow())
        self.setObjectName("NXMotionSetup")
        self.setWindowTitle("Install JModelica")
        self.setMinimumWidth(520)
        lay = QtWidgets.QVBoxLayout(self)
        size = jmodelica.ARCHIVES[jmodelica.platform_key()][2]
        self.state = QtWidgets.QLabel()
        self.state.setObjectName("jmodelicaStatus")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        about = QtWidgets.QLabel(
            f"JModelica compiles the mechanism's Modelica model. It is a program of its own with its own "
            f"licences (GPL-3.0 or CPL-1.0, and others), not part of NX-Style. Installing downloads release {jmodelica.RELEASE} ({size} MB) from the "
            f"JModelica project's page on GitHub, checks its SHA-256 and unpacks it into {jmodelica.install_dir()}.")
        about.setWordWrap(True)
        lay.addWidget(about)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        self.download = buttons.addButton("Download and Install", QtWidgets.QDialogButtonBox.ActionRole)
        self.download.setObjectName("downloadInstall")
        self.local = buttons.addButton("Install from File...", QtWidgets.QDialogButtonBox.ActionRole)
        self.local.setObjectName("installFromFile")
        self.local.setToolTip(f"The release's {jmodelica.archive_name()}, downloaded on another computer")
        lay.addWidget(buttons)
        buttons.rejected.connect(self.reject)
        self.download.clicked.connect(lambda: self.install(None))
        self.local.clicked.connect(self.choose)
        self.refresh()

    def refresh(self):
        self.state.setText(f"JModelica: {jmodelica.status(home())}")

    def choose(self):
        path, _f = QtWidgets.QFileDialog.getOpenFileName(self, "Install from File", "", jmodelica.archive_name())
        if path:
            self.install(path)

    def install(self, archive):
        self.accept()
        install(archive)


def install(archive=None, done=None):
    """Install the pinned JModelica in the background."""
    def finished(found):
        tell(f"Installed JModelica {found}" + (f"\n\n{jmodelica.missing_c_compiler(found)}"
                                                if jmodelica.missing_c_compiler(found) else ""))
        if done:
            done(found)
    return background.Task("Install JModelica", lambda cancelled, progress: jmodelica.install(archive, progress, cancelled),
                           finished, quiet=(jmodelica.JModelicaError,)).start()


def setup():
    dialog = SetupDialog()
    dialog.show()
    return dialog


# ------------------------------------------------------------------ the mechanism and its model
def mechanism_check():
    from . import motion_fc
    found = read("Mechanism Check")
    if found:
        asm, reading = found
        attempt("Mechanism Check", lambda: tell(f"Mechanism of {asm.Label}\n\n{motion_fc.describe(reading)}"))


def _model(title):
    from .motion_modelica import generate
    found = read(title)
    if not found:
        return None
    asm, reading = found
    source = App.ActiveDocument.FileName or App.ActiveDocument.Label
    return attempt(title, lambda: generate(reading.mechanism, asm.Label, source=os.path.basename(source)))


def export_modelica():
    title = "Export Modelica Model"
    model = _model(title)
    path = model and ask_file(title, f"{model.name}.mo", "Modelica (*.mo)")
    if path:
        write_model(model, path)


def write_model(model, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(model.text)
    tell(f"Wrote {path}\n\nModel {model.name}: {len(model.links) - 1} moving link(s), {len(model.parameters)} "
         "parameter(s). It uses the Modelica Standard Library 3.2 and needs nothing else; edit it freely, NX-Style "
         "writes it again only on request.")


def export_fmu():
    title = "Export FMU"
    found = compiler(title)
    model = found and _model(title)
    path = model and ask_file(title, f"{model.name}.fmu", "FMU (*.fmu)")
    if path:
        return write_fmu(model, path, found)


def write_fmu(model, path, found, done=None):
    def work(cancelled, progress):
        progress(None, "Compiling the model")
        jmodelica.pack(jmodelica.compile_model(model.text, model.name, found, cancelled), path)
        return path

    def finished(_path):
        tell(f"Wrote {path}\n\nAn FMI 2.0 co-simulation FMU of {model.name} for {jmodelica.platform_key()}, with its "
             "solver inside, compiled by JModelica " + found.version + ".")
        if done:
            done(path)
    return background.Task("Export FMU", work, finished, quiet=(jmodelica.JModelicaError,)).start()


# ------------------------------------------------------------------ examples
def example(name):
    from . import motion_examples
    title = {"fourbar": "Four-Bar Linkage", "arm": "Robot Arm"}[name]
    doc = App.newDocument(title.replace("-", "").replace(" ", ""))
    doc.openTransaction(title)
    result = getattr(motion_examples, name)(doc)
    doc.commitTransaction()
    Gui.activeDocument().activeView().viewIsometric()
    Gui.SendMsgToActiveView("ViewFit")
    return result


COMMANDS = {
    "NXStyle_MotionSetup": Command(
        "Install JModelica", "Which Modelica compiler the Motion application uses; download and install it",
        "setup", setup, "nothing"),
    "NXStyle_MotionMechanism": Command(
        "Mechanism Check", "Read the active assembly as a mechanism: its links with their mass, its joints, degrees of "
        "freedom, closed loops and redundant constraints", "mechanism", mechanism_check),
    "NXStyle_MotionExportModelica": Command(
        "Export Modelica Model", "Write the active assembly as a Modelica model (.mo) that you can read and edit",
        "export_mo", export_modelica, "idle"),
    "NXStyle_MotionExportFmu": Command(
        "Export FMU", "Compile the active assembly's Modelica model with JModelica into an FMI 2.0 co-simulation FMU for "
        "other simulation programs", "export_fmu", export_fmu, "idle"),
    "NXStyle_MotionExampleFourBar": Command(
        "Four-Bar Linkage", "A new document with a crank-rocker linkage whose lengths are in a spreadsheet",
        "fourbar", lambda: example("fourbar"), "nothing"),
    "NXStyle_MotionExampleArm": Command(
        "Robot Arm", "A new document with a six-axis robot arm", "arm", lambda: example("arm"), "nothing"),
}


def commands():
    return COMMANDS if enabled() else {}