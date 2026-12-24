# SPDX-License-Identifier: LGPL-2.1-or-later
"""Machines that run live (Motion > Machine): motors and sensors, the machine at work in the 3D view, its export.

The machine runs in a process of its own (twin_server.py), and this window is one of its clients: it shows the parts
where the machine has them, and offers the signals to try them by hand. A panel or a controller in another program,
such as MyLibreLab, connects to the same server."""

import os
import re
import tempfile

import FreeCAD as App
import FreeCADGui as Gui

from . import background, jmodelica, motion_doc, motion_ui, twin_doc, twin_machine, twin_wiring
from .motion_core import MotionError
from .qt import QtCore, QtWidgets
from .twin_client import PORT, Link, Process

FRAME_MS = 40


class LivePanel:
    """The running machine: its parts in the 3D view, its signals in a table. Closing ends it (when it was started here)
    and puts the parts back."""

    def __init__(self, sim, reading, document, link, process=None, folder=None):
        self.sim, self.reading, self.document = sim, reading, document
        self.link, self.process, self.folder = link, process, folder
        self.values, self.fields, self.error, self.is_open = {}, {}, "", True
        self.frames, self.queue, self.typed = 0, [], set()
        d = link.description
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Machine")
        lay = QtWidgets.QVBoxLayout(self.form)
        self.state = QtWidgets.QLabel("Starting")
        self.state.setObjectName("machineState")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.address = QtWidgets.QLineEdit(f"link://127.0.0.1:{link.port}")
        self.address.setObjectName("machineAddress")
        self.address.setReadOnly(True)
        self.address.setToolTip("The connection for the Board element of MyLibreLab, or for any client of Board Link")
        row = QtWidgets.QFormLayout()
        row.addRow("Connection", self.address)
        lay.addLayout(row)
        buttons = QtWidgets.QHBoxLayout()
        self.pause = self._button("Pause", "machinePause", buttons, self._pause)
        self.pause.setCheckable(True)
        self._button("Reset", "machineReset", buttons, lambda: self._control("reset"))
        inputs = [s for s in d["signals"] if s["direction"] == "in"]
        if any(s["name"] == "enable" for s in inputs):
            self._button("Drives On", "machineOn", buttons, self._on).setToolTip("Gives the drives their power")
            stop = self._button("STOP", "machineStop", buttons, lambda: self._write("enable", False))
            stop.setStyleSheet("QPushButton {background: #B3261E; color: white; font-weight: bold;}")
            stop.setToolTip("Takes the drives' power at once, whoever has switched them on")
        lay.addLayout(buttons)
        form = QtWidgets.QFormLayout()
        for s in inputs:
            if s["name"] != "enable":
                form.addRow(s["name"], self._field(s))
        lay.addLayout(form)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setObjectName("machineSignals")
        self.table.setHorizontalHeaderLabels(["Signal", "Value", "Unit"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.outputs = [s for s in d["signals"] if s["direction"] == "out"]
        self.table.setRowCount(len(self.outputs))
        for k, s in enumerate(self.outputs):
            for column, text in enumerate((s["name"], "", s.get("unit", ""))):
                item = QtWidgets.QTableWidgetItem(text)
                item.setToolTip(s.get("description", ""))
                self.table.setItem(k, column, item)
        self.table.setMinimumHeight(min(320, 40 + 24 * len(self.outputs)))
        lay.addWidget(self.table, 1)
        same = d.get("fingerprint") == document["fingerprint"]
        names = [link["name"] for link in document["links"]]
        self.fits = "poses" in [a["name"] for a in d.get("auxiliary", [])] and d.get("links") == names
        if not same:
            note = QtWidgets.QLabel("This is not the machine that the assembly describes now: it was exported before a change, "
                                    "or is another one." + ("" if self.fits else " Its parts cannot be shown here."))
            note.setObjectName("machineStale")
            note.setWordWrap(True)
            note.setStyleSheet("color: #B3261E;")
            lay.insertWidget(0, note)
        self.wanted = [s["name"] for s in self.outputs] + (["poses"] if self.fits else [])
        self.timer = QtCore.QTimer(self.form)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._tick)
        from .motion_panels import hide_markers
        self.hidden = hide_markers(sim.Assembly)
        self.timer.start()

    @staticmethod
    def _button(text, name, row, action):
        b = QtWidgets.QPushButton(text)
        b.setObjectName(name)
        b.clicked.connect(lambda *_a: action())
        row.addWidget(b)
        return b

    def _field(self, s):
        from .motion_panels import spin
        name = s["name"]
        if s["type"] == "bool":
            w = QtWidgets.QCheckBox()
            w.setChecked(bool(s.get("initial")))
            w.toggled.connect(lambda on: self._type(name, bool(on)))
        elif s["type"] == "string":
            w = QtWidgets.QLineEdit(s.get("initial") or "")
            w.editingFinished.connect(lambda: self._type(name, w.text()))
        else:
            whole = s["type"] == "int"
            w = spin(s.get("initial") or 0.0, 0 if whole else 4, s.get("min", -1e9), s.get("max", 1e9))
            w.setSuffix(f" {s['unit']}" if s.get("unit") else "")
            w.setKeyboardTracking(False)
            w.valueChanged.connect(lambda value: self._type(name, int(value) if whole else float(value)))
        w.setObjectName(f"input {name}")
        w.setToolTip(s.get("description", ""))
        self.fields[name] = w
        return w

    def getStandardButtons(self):
        close = QtWidgets.QDialogButtonBox.Close
        return int(getattr(close, "value", close))           # PySide6's flags are enums

    # ---------------------------------------------------------------- talking to the machine
    def _send(self, message):
        try:
            self.link.ask(message)
        except twin_wiring.WiringError as e:
            self._lost(str(e))

    def _write(self, name, value):
        self._send({"op": "exchange", "set": {name: value}, "get": []})

    def _type(self, name, value):
        self.typed.add(name)
        self._write(name, value)

    def _on(self):
        """The drives get power when ``enable`` changes to true, so it is switched off first. What the fields show is
        sent along: another client may have written since. In a machine that another program has started, only what was
        typed here: the other fields do not know its targets, and the machine would move to where they stand."""
        fields = {n: w for n, w in self.fields.items() if self.process or n in self.typed}
        self._write("enable", False)
        self._send({"op": "exchange", "get": [], "set": {
            **{n: w.isChecked() if isinstance(w, QtWidgets.QCheckBox) else w.text() if isinstance(w, QtWidgets.QLineEdit)
               else int(w.value()) if w.decimals() == 0 else w.value() for n, w in fields.items()}, "enable": True}})

    def _control(self, action):
        self._send({"op": "control", "action": action})

    def _pause(self):
        self._control("pause" if self.pause.isChecked() else "run")

    def _lost(self, reason):
        self.error = reason
        self.timer.stop()
        self.state.setText(reason)

    def _tick(self):
        if not motion_doc.alive(self.sim):
            self.timer.stop()                                # the Solution or its document is gone
            return
        try:
            replies = self.link.look()
        except twin_wiring.WiringError as e:
            self._lost(str(e))
            return
        shown = None
        for reply in replies:
            if not reply.get("ok"):
                self.state.setText(reply["error"]["message"])
            elif reply.get("values"):
                shown = reply
        if shown:
            self._show(shown)
        if self.link.waiting <= 1:
            self._send({"op": "exchange", "get": self.wanted})

    def _show(self, reply):
        import numpy as np

        from .motion_core import Pose
        self.values, clock = reply["values"], reply["time"]
        self.frames += 1
        speed = clock["realtime_factor"]
        self.state.setText(f"{clock['state'].capitalize()}, {clock['sim_s']:.2f} s" + (
            f", {100 * speed:.0f} % of real time" if speed is not None else "") + (
            f"\n{self.values['fault']}" if self.values.get("fault") else ""))
        if self.pause.isChecked() != (clock["state"] == "paused"):
            self.pause.setChecked(clock["state"] == "paused")        # another client may have done it
        if self.frames % 3 == 1:                             # a number that changes faster cannot be read
            for k, s in enumerate(self.outputs):
                value = self.values[s["name"]]
                self.table.item(k, 1).setText(("off", "on")[value] if isinstance(value, bool) else
                                              f"{value if abs(value) > 1e-9 else 0:.4g}" if isinstance(value, float) else str(value))
        if not self.fits:
            return
        pose, numbers = Pose(len(self.reading.mechanism.links)), self.values["poses"]
        for k, link in enumerate(self.document["links"]):
            x, y, z, w = numbers[7 * k + 3:7 * k + 7]
            if link["index"] < len(pose.d):
                pose.d[link["index"]] = np.array(numbers[7 * k:7 * k + 3]) / 1000
                pose.Q[link["index"]] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
        if not motion_doc.show(self.sim, self.reading, pose):
            self.timer.stop()

    # ---------------------------------------------------------------- the end
    def _end(self):
        from .motion_panels import show_markers
        self.is_open = False
        self.timer.stop()
        try:
            self.link.close()
            if self.process:
                self.process.stop()
            if self.folder:
                self.folder.cleanup()
            show_markers(self.hidden)
            motion_doc.leave(self.sim, self.reading)
        finally:
            Gui.Control.closeDialog()
        return True

    accept = reject = _end


# ------------------------------------------------------------------ commands
def _ready(title):
    """(Solution, Reading, Twin) of the current Solution, or None when it was refused (and shown)."""
    sim = motion_ui.current(quiet=True)
    if sim is None:
        motion_ui.tell(f"{title}\n\nThis document has no motors or sensors yet. Put a motor on a joint with Machine > DC Motor, "
                       "Stepper Motor or Servo.")
        return None
    made = motion_ui.attempt(title, lambda: twin_doc.machine(sim))
    return made and (sim, *made)


def run(done=None, port=PORT):
    """Compile the machine if its structure is new, start it, and show it."""
    title = "Run Machine"
    found = motion_ui.compiler(title)
    ready = found and _ready(title)
    if not ready:
        return None
    sim, reading, twin = ready
    where = (sim.Document.Name, sim.Name)
    folder = tempfile.TemporaryDirectory(prefix="nxstyle-live-", ignore_cleanup_errors=True)

    def work(cancelled, progress):
        progress(None, "Compiling the model")
        path = twin.write(os.path.join(folder.name, "machine.fmu"), found, cancelled, exact=False)
        progress(None, "Starting the machine")
        process = Process(path, port)
        process.wait(cancelled)
        return process

    def finished(process):
        if where[0] not in App.listDocuments() or App.getDocument(where[0]).getObject(where[1]) is None \
                or Gui.Control.activeDialog():
            process.stop()                                   # closed, deleted, or something else was begun meanwhile
            folder.cleanup()
            return
        panel = LivePanel(sim, reading, twin.document, Link("127.0.0.1", process.ready["port"]), process, folder)
        motion_ui.show(panel)
        if done:
            done(panel)
    return background.Task(title, work, finished, stopped=folder.cleanup,
                           quiet=(jmodelica.JModelicaError, MotionError)).start()


def watch(port=None):
    """Show a machine that another program has started, such as MyLibreLab from an exported machine file."""
    title = "Watch Machine"
    ready = _ready(title)
    if not ready:
        return None
    if port is None:
        port, given = QtWidgets.QInputDialog.getInt(Gui.getMainWindow(), title, "Port of the running machine", PORT, 1, 65535)
        if not given:
            return None
    try:
        link = Link("127.0.0.1", port)
    except twin_wiring.WiringError as e:
        motion_ui.tell(f"{title}\n\n{e}\n\nStart the machine first, for example with the diagram in MyLibreLab, or use Run "
                       "Machine.")
        return None
    sim, reading, twin = ready
    panel = LivePanel(sim, reading, twin.document, link)
    motion_ui.show(panel)
    return panel


def export():
    title = "Export Machine"
    found = motion_ui.compiler(title)
    ready = found and _ready(title)
    if ready:
        name = re.sub(r"[^\w-]+", "_", ready[2].document["title"]).strip("_").lower() or "machine"
        path = motion_ui.ask_file(title, f"{name}.fmu", "Machine (*.fmu)")
        if path:
            return write(ready[2], path, found)


def write(twin, path, found, done=None):
    def work(cancelled, progress):
        progress(None, "Compiling the model")
        return twin.write(path, found, cancelled)

    def finished(_path):
        motion_ui.tell(
            f"Wrote {path}\n\nA machine for {jmodelica.platform_key()}: choose it as the plant of the Board element in "
            f"MyLibreLab, or run  python {os.path.basename(path)}  and connect to link://127.0.0.1:{PORT}. It needs Python "
            "3.9 or newer, but no FreeCAD. It is also an FMI 2.0 co-simulation FMU for other programs.\n\n"
            + twin_doc.describe(twin.document))
        if done:
            done(path)
    return background.Task("Export Machine", work, finished, quiet=(jmodelica.JModelicaError, MotionError)).start()


def check_file(path=None):
    """Whether an exported machine is still that of the assembly."""
    title = "Check Machine File"
    sim = motion_ui.current()
    if sim is None:
        return None
    if path is None:
        folder = os.path.dirname(App.ActiveDocument.FileName) or os.path.expanduser("~")
        path, _f = QtWidgets.QFileDialog.getOpenFileName(Gui.getMainWindow(), title, folder, "Machine (*.fmu)")
        if not path:
            return None
    try:
        reason = twin_doc.stale(path, sim)
    except (MotionError, twin_machine.MachineError) as e:
        reason = str(e)
    motion_ui.tell(f"{title}\n\n" + (reason or f"{os.path.basename(path)} is the machine that {sim.Label} describes."))
    return not reason


def example(name):
    from . import twin_examples
    title = {"axis": "Motor Axis", "crank": "Motor Crank", "arm": "Servo Arm"}[name]
    doc = App.newDocument(title.replace(" ", ""))
    doc.openTransaction(title)
    result = getattr(twin_examples, name)(doc)
    doc.commitTransaction()
    Gui.activeDocument().activeView().viewIsometric()
    Gui.SendMsgToActiveView("ViewFit")
    return result


Command = motion_ui.Command
COMMANDS = {
    "NXStyle_TwinDCMotor": Command(
        "DC Motor", "A DC motor with a gear on a joint, commanded by its voltage", "dc_motor",
        lambda: motion_ui.new_element("DCMotor"), "idle"),
    "NXStyle_TwinStepper": Command(
        "Stepper Motor", "A stepper motor with a gear on a joint, commanded in steps; overloaded, it loses steps", "stepper",
        lambda: motion_ui.new_element("Stepper"), "idle"),
    "NXStyle_TwinServo": Command(
        "Servo", "A motor with its own position controller on a joint, with limited speed and torque", "servo",
        lambda: motion_ui.new_element("Servo"), "idle"),
    "NXStyle_TwinSensor": Command(
        "Sensor", "An encoder, a potentiometer or a limit switch on a joint, or its true position", "sensor",
        lambda: motion_ui.new_element("Sensor"), "idle"),
    "NXStyle_TwinRun": Command(
        "Run Machine", "Run the mechanism live: operate its motors here or from a panel in MyLibreLab, and see the parts move",
        "twin_run", lambda: run(), "idle"),
    "NXStyle_TwinWatch": Command(
        "Watch Machine", "Show a machine that another program has started, such as a diagram in MyLibreLab", "twin_watch",
        lambda: watch(), "idle"),
    "NXStyle_TwinExport": Command(
        "Export Machine", "Write the mechanism with its motors and sensors as one file that runs without FreeCAD: an FMU "
        "that Python starts as a server for MyLibreLab", "twin_export", export, "idle"),
    "NXStyle_TwinCheck": Command(
        "Check Machine File", "Whether an exported machine still belongs to the assembly as it is now", "twin_check",
        lambda: check_file(), "idle"),
    "NXStyle_TwinExampleAxis": Command(
        "Motor Axis", "A new document with an arm that a DC motor lifts: gear, brake, encoder and potentiometer", "axis",
        lambda: example("axis"), "nothing"),
    "NXStyle_TwinExampleCrank": Command(
        "Motor Crank", "A new document with a four-bar linkage, a DC motor on its crank and a limit switch on its rocker",
        "fourbar", lambda: example("crank"), "nothing"),
    "NXStyle_TwinExampleArm": Command(
        "Servo Arm", "A new document with the six-axis robot arm and a servo on every joint", "arm", lambda: example("arm"),
        "nothing"),
}
