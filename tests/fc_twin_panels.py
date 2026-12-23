# SPDX-License-Identifier: LGPL-2.1-or-later
"""Machines that run live, in a real FreeCAD with its window (not part of the unit tests; it needs JModelica):

    python launch_nx.py --run tests/fc_twin_panels.py --env NXSTYLE_OUT=<folder for the pictures>

The panel's own buttons, a second program at the same machine as MyLibreLab is, a machine started elsewhere, one that
ends while it is shown, and the document closed meanwhile. Prints one line per check, exits non-zero when one fails."""

import os
import sys
import tempfile
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui

from nxstyle import background, motion_doc, motion_fc, motion_ui, shell, twin_client, twin_doc, twin_ui, twin_wiring
from nxstyle.qt import QtWidgets

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
P = App.Placement
failures, said = [], []
motion_ui.tell = said.append


def check(ok, what, detail=""):
    print(("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else ""), flush=True)
    if not ok:
        failures.append(what)


def settle(until=None, limit=60):
    """Let the window work until ``until()``, or for ``limit`` seconds when there is none. Whether it came to that."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        if until and until():
            return True
        time.sleep(0.005)
    return until is None


def click(panel, name):
    panel.form.findChild(QtWidgets.QPushButton, name).click()


def picture(name):
    settle(limit=0.3)
    Gui.getMainWindow().grab().save(os.path.join(OUT, name + ".png"))


def places(asm):
    return {c.obj.Name: P(c.obj.Placement) for c in motion_fc.components(asm)}


def same(asm, before, tol=1e-6):
    now = places(asm)
    return all(now[n].isSame(p, tol) for n, p in before.items())


def started():
    """The panel of the current document's machine."""
    panels = []
    said.clear()
    twin_ui.run(panels.append, port=19150)
    settle(lambda: panels or (said and not background.busy()))
    if not panels:
        raise RuntimeError(f"the machine did not start: {said}")
    settle(lambda: panels[0].frames > 3, 10)
    return panels[0]


def close():
    if Gui.Control.activeDialog():
        panel = motion_ui.shown.get("panel")
        if isinstance(panel, twin_ui.LivePanel) and panel.is_open:
            panel.reject()
        else:
            Gui.Control.closeDialog()
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    settle(limit=0.2)


# --------------------------------------------------------------------------
def ribbon():
    shell.switch_application("motion")
    Gui.runCommand("NXStyle_TwinExampleAxis")
    settle(limit=0.5)
    shell.instance().ribbon.select("Machine")
    picture("ribbon")
    names = [n for n in twin_ui.COMMANDS if n not in Gui.listCommands()]
    check(not names, "every command is registered", names)
    active = {n: bool(Gui.Command.get(n).isActive()) for n in twin_ui.COMMANDS}
    check(all(active.values()), "and can be used with the axis open", active if not all(active.values()) else "")


def dialogs():
    twin_ui.example("axis")
    sim = motion_ui.current(quiet=True)
    for element in [o for o in sim.Group if motion_doc.kind_of(o) in twin_doc.KINDS]:
        from nxstyle import motion_panels
        motion_panels.edit(element)
        settle(limit=0.2)
        shown = bool(Gui.Control.activeDialog())
        picture(f"dialog_{element.Label}")
        Gui.Control.closeDialog()
        settle(limit=0.1)
        check(shown, f"the dialog of {element.Label} opens")
    for name in ("DCMotor", "Stepper", "Servo", "Sensor"):
        Gui.runCommand(f"NXStyle_Twin{name}")
        settle(limit=0.2)
        check(bool(Gui.Control.activeDialog()), f"the dialog of a new {name} opens", said[-1:] or "")
        if Gui.Control.activeDialog():
            motion_ui.shown["panel"].reject()
        settle(limit=0.1)


def by_hand():
    twin_ui.example("axis")
    asm = motion_ui.current(quiet=True).Assembly
    before = places(asm)
    panel = started()
    check(panel.fits and not panel.form.findChild(QtWidgets.QLabel, "machineStale"), "the running machine is the assembly's")
    settle(limit=0.5)
    check(abs(panel.values["Level.angle"]) < 0.01 and same(asm, before, 0.05), "it waits at the drawn position without power",
          panel.values["Level.angle"])
    panel.fields["Motor.voltage"].setValue(6.0)
    settle(limit=0.5)
    check(abs(panel.values["Level.angle"]) < 0.01, "a voltage without power moves nothing", panel.values["Level.angle"])
    click(panel, "machineOn")
    check(settle(lambda: panel.values["Level.angle"] > 20, 10), "Drives On: the arm rises", panel.values["Level.angle"])
    click(panel, "machineStop")
    settle(lambda: not panel.values["drives_on"], 2)
    settle(limit=0.3)
    at = panel.values["Level.angle"]
    settle(limit=0.5)
    check(not panel.values["drives_on"] and abs(panel.values["Level.angle"] - at) < 0.02, "STOP: the brake holds it", at)
    arm = asm.Document.getObject("Arm").Placement
    turned = arm.Rotation.multiply(before["Arm"].Rotation.inverted())
    check(abs(App.Units.Quantity(f"{turned.Angle} rad").getValueAs("deg").Value - at) < 0.05,
          "the arm in the 3D view is turned by that angle", (round(at, 3), turned))
    picture("axis_running")
    n, t = panel.frames, time.monotonic()
    settle(limit=2)
    check((panel.frames - n) / (time.monotonic() - t) > 10, "pictures per second", round((panel.frames - n) / 2, 1))
    click(panel, "machinePause")
    settle(limit=0.3)
    check(panel.state.text().startswith("Paused"), "Pause", panel.state.text())
    click(panel, "machinePause")
    click(panel, "machineReset")
    check(settle(lambda: abs(panel.values["Level.angle"]) < 0.01, 5), "Reset puts it back")
    process = panel.process.process
    panel.reject()
    settle(limit=0.2)
    check(same(asm, before, 1e-9) and not Gui.Control.activeDialog(), "Close puts the parts back")
    check(process.poll() is not None, "and ends the machine's process")


def another_program():
    """What the Board element does: a controller of its own writes, the window follows."""
    twin_ui.example("axis")
    panel = started()
    other = twin_wiring.LinkClient("127.0.0.1", panel.link.port, 5, "a controller")

    def exchange(values, wanted=()):
        return other.request({"op": "exchange", "set": values, "get": list(wanted)})["values"]
    exchange({"enable": False})
    end, angle = time.monotonic() + 5, 0.0
    while time.monotonic() < end:                            # a proportional controller for 45 degrees
        angle = exchange({"enable": True, "Motor.voltage": max(-24.0, min(24.0, 0.2 * (45 - angle)))},
                         ["Level.angle"])["Level.angle"]
        settle(limit=0.01)
    check(38 < angle < 46, "a controller in another program holds the arm near 45 deg", angle)
    check(abs(panel.values["Level.angle"] - angle) < 0.5 and panel.values["drives_on"], "and the window shows it",
          panel.values["Level.angle"])
    click(panel, "machineStop")
    settle(limit=0.2)
    exchange({"enable": True, "Motor.voltage": 24.0})
    settle(limit=0.3)
    check(not panel.values["drives_on"], "STOP in the window: the controller cannot go on without switching them on again")
    other.close()
    panel.reject()


def started_elsewhere():
    twin_ui.example("crank")
    sim = motion_ui.current(quiet=True)
    before = places(sim.Assembly)
    _reading, twin = twin_doc.machine(sim)
    path = os.path.join(OUT, "crank.fmu")
    written = []
    twin_ui.write(twin, path, motion_ui.compiler("test"), written.append)
    settle(lambda: written or (said and not background.busy()))
    check(written == [path] and os.path.isfile(path), "Export Machine writes the file", said[-1:])
    picture("crank_exported")
    check(twin_ui.check_file(path) is True, "Check Machine File finds it up to date")
    process = twin_client.Process(path, 19150)
    process.wait()
    panel = twin_ui.watch(process.ready["port"])
    settle(lambda: panel.frames > 3, 10)
    other = twin_wiring.LinkClient("127.0.0.1", process.ready["port"], 5, "a controller")
    for values in ({"enable": False}, {"enable": True, "Motor.voltage": 6.0}):
        other.request({"op": "exchange", "set": values, "get": []})

    def hold(limit):                                         # the controller goes on asking, or the watchdog stops the drives
        end = time.monotonic() + limit
        while time.monotonic() < end:
            other.request({"op": "exchange", "get": []})
            settle(limit=0.1)
    hold(0.5)
    click(panel, "machineStop")
    hold(0.3)
    click(panel, "machineOn")
    hold(1.0)
    check(panel.values["drives_on"] and panel.values["Turn.speed"] > 100,
          "Drives On while watching keeps the voltage of the controller", panel.values["Turn.speed"])
    click(panel, "machineStop")
    other.close()
    settle(limit=0.3)
    panel.fields["Motor.voltage"].setValue(12.0)
    click(panel, "machineOn")
    settle(lambda: panel.values["Swing.angle"] > 130, 10)
    picture("crank_running")
    check(not same(sim.Assembly, before, 1), "Watch Machine shows one that was started elsewhere", panel.values["Swing.angle"])
    process.stop()
    settle(lambda: panel.error, 10)
    check(bool(panel.error), "its end is said", panel.error)
    panel.reject()
    settle(limit=0.1)
    check(same(sim.Assembly, before, 1e-9), "and the parts go back")
    check(twin_ui.watch(process.ready["port"]) is None and "Start the machine first" in said[-1], "nothing to watch is said")
    sim.Document.getObject("Lengths").set("crank", "=55 mm")
    sim.Document.recompute()
    check(twin_ui.check_file(path) is False and "Export it again" in said[-1], "an old file is found out", said[-1:])
    process = twin_client.Process(path, 19150)
    process.wait()
    panel = twin_ui.watch(process.ready["port"])
    settle(lambda: panel.frames > 3, 10)
    note = panel.form.findChild(QtWidgets.QLabel, "machineStale")
    check(note is not None, "and so is an old machine that runs", note and note.text())
    panel.reject()
    process.stop()


def servo_arm():
    twin_ui.example("arm")
    panel = started()
    for k, angle in enumerate((30, 25, 35, 0, 40, 0), 1):
        panel.fields[f"Axis{k}.target"].setValue(angle)
    click(panel, "machineOn")
    settle(limit=3)
    check(all(abs(panel.values[f"Axis{k}.angle"] - a) < 0.05 for k, a in enumerate((30, 25, 35, 0, 40, 0), 1)),
          "the arm goes where the six fields say", [round(panel.values[f"Axis{k}.angle"], 3) for k in range(1, 7)])
    picture("arm_running")
    n, t = panel.frames, time.monotonic()
    settle(limit=2)
    check((panel.frames - n) / (time.monotonic() - t) > 10, "pictures per second", round((panel.frames - n) / 2, 1))
    panel.reject()


def document_closed():
    twin_ui.example("axis")
    panel = started()
    process = panel.process.process
    App.closeDocument(App.ActiveDocument.Name)
    settle(limit=0.3)
    panel.reject()
    settle(limit=0.2)
    check(not Gui.Control.activeDialog() and process.poll() is not None,
          "Close works when the document was closed meanwhile, and ends the process")


def main():
    window = Gui.getMainWindow()
    window.resize(1600, 950)
    only = os.environ.get("NXSTYLE_ONLY", "").split(",")
    for step in (ribbon, dialogs, by_hand, another_program, started_elsewhere, servo_arm, document_closed):
        if only != [""] and step.__name__ not in only:
            continue
        said.clear()
        try:
            step()
        except Exception:
            check(False, step.__name__, " | ".join(traceback.format_exc().strip().splitlines()[-4:]))
        close()
    print(f"{len(failures)} failed", flush=True)


main()
sys.exit(1 if failures else 0)
