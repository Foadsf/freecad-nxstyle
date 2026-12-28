# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's commands (NX Motion's role): FreeCAD's assembly as a mechanism, JModelica as the
solver. The mechanism is read in motion_fc, the model written in motion_modelica."""

import os
import re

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


class Result:
    """A solved Solution: what was read, and what came out."""

    def __init__(self, sim, reading, solution, key):
        self.name, self.reading, self.solution, self.key = sim.Name, reading, solution, key


results = {}                            # (document name, Solution name) -> Result


def show_setup():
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


def generate(reading):
    from .motion_modelica import generate as write
    source = reading.document.FileName or reading.document.Label
    return write(reading.mechanism, reading.asm.Label, source=os.path.basename(source))


def _model(title):
    """The Modelica model of the current Solution, or of the bare assembly when there is none."""
    from . import motion_doc
    sim = current(quiet=True)
    if sim is not None:
        return attempt(title, lambda: generate(motion_doc.read(sim)))
    found = read(title)
    return found and attempt(title, lambda: generate(found[1]))


# ------------------------------------------------------------------ solutions
def current(quiet=False):
    """The Solution to work on: the selected one (or that of a selected element), else the document's last."""
    from . import motion_doc
    for o in Gui.Selection.getSelection():
        sim = o if motion_doc.is_simulation(o) else motion_doc.kind_of(o) and motion_doc.simulation_of(o)
        if sim:
            return sim
    sims = motion_doc.simulations(App.ActiveDocument)
    if not sims and not quiet:
        tell("Motion\n\nThis document has no Solution yet. Start one with Motion > Solution.")
    return sims[-1] if sims else None


shown = {}                              # the Motion dialog that is open: FreeCAD keeps no Python reference to it


def show(panel):
    shown["panel"] = panel
    Gui.Control.showDialog(panel)


def new_solution():
    from . import motion_fc, motion_panels
    asm = attempt("Solution", motion_fc.find_assembly)
    if asm:
        show(motion_panels.SolutionPanel(asm))


def new_element(kind):
    """The dialog of a new driver, load or mass, in the current Solution (one is made when there is none)."""
    from . import motion_doc, motion_fc, motion_panels
    title = motion_doc.ELEMENTS[kind][0]

    def action():
        sim = current(quiet=True)
        if sim is None:
            asm = motion_fc.find_assembly()
            motion_fc.read(asm, masses=False)                # refuse before anything is made
            sim = motion_doc.create_simulation(asm)
        else:
            motion_doc.restore(sim)
        return motion_panels.ElementPanel(sim, kind)
    panel = attempt(title, action)
    if panel:
        show(panel)
    return panel


def solve(sim=None, done=None):
    """Solve a Solution in the background, then open its animation."""
    from . import motion_doc, motion_run
    title = "Solve"
    sim = sim or current()
    if sim is None:
        return None

    def prepare():
        reading = motion_doc.read(sim)
        model = generate(reading)
        return reading, model, motion_doc.source_text(sim, model), jmodelica.require(home())
    ready = attempt(title, prepare)
    if ready is None:
        sim.Status = "Not solved"
        return None
    reading, model, text, found = ready
    stop, steps, tolerance = sim.Duration, sim.Steps, sim.Tolerance
    key = signature(sim, model, text)
    where = (sim.Document.Name, sim.Name)

    def work(cancelled, progress):
        return motion_run.solve(reading.mechanism, stop, steps, tolerance, found, cancelled=cancelled, progress=lambda f, t: progress(
            None if f == 0 else f, t), model=model, text=text)

    def finished(solution):
        if where[0] not in App.listDocuments() or App.getDocument(where[0]).getObject(where[1]) is None:
            return                                           # closed or deleted meanwhile
        results[where] = Result(sim, reading, solution, key)
        sim.Status = f"Solved: {stop:g} s in {steps} steps"
        tell(f"{sim.Label} of {reading.asm.Label}: {stop:g} s in {steps} steps\n{reading.mechanism.report()}\n\n"
             f"{solution.summary()}" + "".join(f"\n\n{e.Label}: {m.note}" for e, m in getattr(reading, "moves", ()) if m.note))
        if done:
            done(results[where])
        elif not Gui.Control.activeDialog() and App.ActiveDocument.Name == where[0]:
            animate(sim)

    def failed(message):
        sim.Status = "Failed"
        tell(f"{title}: {sim.Label}\n\n{message}")
    from .motion_core import MotionError
    return background.Task(f"Solve {sim.Label}", work, finished, failed, quiet=(jmodelica.JModelicaError, MotionError)).start()


def signature(sim, model, edited):
    """What a result belongs to: the assembly's model and, if there is one, the edited copy that was solved. Parts that
    were moved and put back differ in the last digit, which is no change; nor is another file name, in the first line."""
    def short(match):
        value = float(match.group())
        return f"{value:.9g}" if abs(value) > 1e-12 else "0"
    text = model.text.partition("\n")[2] + (edited or "")
    return re.sub(r"-?\b\d+\.?\d*(?:e[-+]?\d+)?\b", short, text), sim.Duration, sim.Steps, sim.Tolerance


def result(title, sim=None):
    """The current Solution's result, or None after saying that it is missing or no longer that of the model. Its reading
    is that of the assembly as it is now, with the parts where they are drawn."""
    from . import motion_doc
    sim = sim or current()
    if sim is None:
        return None
    found = results.get((sim.Document.Name, sim.Name))
    if found is None:
        tell(f"{title}\n\n{sim.Label} has not been solved in this session. Use Solve first.")
        return None

    def compare():
        reading = motion_doc.read(sim)
        model = generate(reading)
        return reading, signature(sim, model, motion_doc.source_text(sim, model))
    now = attempt(title, compare)
    if now is None:
        return None
    reading, key = now
    if key != found.key:
        tell(f"{title}\n\n{sim.Label} or its assembly has changed since it was solved. Use Solve again.")
        return None
    found.reading = reading
    return found


def shown_again():
    """After a command that read the assembly: an open dialog that shows a result shows it again."""
    panel = shown.get("panel")
    if Gui.Control.activeDialog() and getattr(panel, "is_open", False):
        try:
            panel.redraw()
        except RuntimeError:                                 # closed by something else than its own button
            panel.is_open = False


def animate(sim=None):
    from . import motion_panels
    sim = sim or current()
    found = result("Animation", sim)
    if found:
        panel = motion_panels.AnimationPanel(sim, found)
        show(panel)
        return panel


def graph():
    from . import motion_panels
    found = result("Graph")
    shown_again()
    if not found:
        return None
    s = found.solution
    drives = [f"{s.mechanism.joints[i].label} driver {'torque' if row == 'rz' else 'force'}" for i, row in s.model.drives]
    table = s.table()
    window = motion_panels.GraphWindow(current().Label, table, drives or [table[1][0]], s.not_determined())
    window.show()
    return window


def export_csv():
    found = result("Export Results")
    shown_again()
    path = found and ask_file("Export Results", f"{current().Label}.csv", "Comma-separated values (*.csv)")
    if path:
        found.solution.write_csv(path)
        tell(f"Wrote {path}\n\n{len(found.solution)} times, every quantity a column with its unit.")


def restore():
    from . import motion_doc
    moved = [s.Label for s in motion_doc.simulations(App.ActiveDocument) if motion_doc.restore(s)]
    tell("Restore Design Position\n\n" + ("The parts are back where they are drawn." if moved else
                                           "The parts are where they are drawn; no result is shown."))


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
    title = {"fourbar": "Four-Bar Linkage", "engine": "Piston Engine", "arm": "Robot Arm"}[name]
    doc = App.newDocument(title.replace("-", "").replace(" ", ""))
    doc.openTransaction(title)
    result = getattr(motion_examples, name)(doc)
    doc.commitTransaction()
    Gui.activeDocument().activeView().viewIsometric()
    Gui.SendMsgToActiveView("ViewFit")
    return result


COMMANDS = {
    "NXStyle_MotionSolution": Command(
        "Solution", "Start a motion simulation of the active assembly: time, steps, gravity", "solution", new_solution, "idle"),
    "NXStyle_MotionLink": Command(
        "Link", "Give a part a density or mass properties of its own", "link", lambda: new_element("Link"), "idle"),
    "NXStyle_MotionDriver": Command(
        "Driver", "Move a joint in a prescribed way: constant speed, harmonic, a smooth step, or a formula of time",
        "driver", lambda: new_element("Driver"), "idle"),
    "NXStyle_MotionJoint": Command(
        "Joint Properties", "The initial velocity and the friction of a joint", "friction",
        lambda: new_element("JointProperties"), "idle"),
    "NXStyle_MotionSpring": Command(
        "Spring and Damper", "A spring with a damper, in a joint or between points of two parts", "spring",
        lambda: new_element("Spring"), "idle"),
    "NXStyle_MotionForce": Command(
        "Force", "A force on a part, constant or a formula of time, fixed in space or turning with the part", "force",
        lambda: new_element("Force"), "idle"),
    "NXStyle_MotionTorque": Command(
        "Torque", "A torque on a part or in a joint, constant or a formula of time", "torque",
        lambda: new_element("Torque"), "idle"),
    "NXStyle_MotionSolve": Command(
        "Solve", "Compile the mechanism with JModelica and simulate it; then play the result", "solve", lambda: solve(), "idle"),
    "NXStyle_MotionAnimation": Command(
        "Animation", "Play the solved motion on the assembly; closing puts the parts back", "animation",
        lambda: animate(), "idle"),
    "NXStyle_MotionGraph": Command(
        "Graph", "Plot displacements, velocities, accelerations, joint reactions and driver torques over time", "graph",
        lambda: graph()),
    "NXStyle_MotionExportCsv": Command(
        "Export Results", "Write every quantity of the solved motion to a CSV file for a spreadsheet", "csv", export_csv),
    "NXStyle_MotionRestore": Command(
        "Restore Design Position", "Put the parts back where they were before a result was shown", "restore", restore, "idle"),
    "NXStyle_MotionSetup": Command(
        "Install JModelica", "Which Modelica compiler the Motion application uses; download and install it",
        "setup", show_setup, "nothing"),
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
    "NXStyle_MotionExampleEngine": Command(
        "Piston Engine", "A new document with a single-cylinder engine, cut open: crankshaft, connecting rod and piston",
        "engine", lambda: example("engine"), "nothing"),
    "NXStyle_MotionExampleArm": Command(
        "Robot Arm", "A new document with a six-axis robot arm", "arm", lambda: example("arm"), "nothing"),
}


def commands():
    from . import optimize_ui, robot_ui, tolerance_ui, twin_ui
    return {**COMMANDS, **robot_ui.COMMANDS, **tolerance_ui.COMMANDS, **optimize_ui.COMMANDS,
            **twin_ui.COMMANDS} if enabled() else {}
