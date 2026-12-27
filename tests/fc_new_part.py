# SPDX-License-Identifier: LGPL-2.1-or-later
"""A new part the user asks for gets NX's template; one a script makes is left alone (run with freecadcmd,
which gets an off-screen main window; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_new_part.py

The template was only applied to documents registered by a method nothing called, so File > New and Ctrl+N
made an empty document. The routes used here are FreeCAD's own: the Std_New action (File menu, ribbon, Quick
Access, Ctrl+N), the Command Finder and the Start page's tile. Prints one line per check, writes them to
results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def main():
    Gui.showMainWindow()
    from PySide6 import QtWidgets
    from nxstyle import shell
    from PySide6 import QtCore
    Gui.activateWorkbench("PartDesignWorkbench")
    mw = Gui.getMainWindow()
    # the shell's state that the template uses, without building the whole ribbon UI (too slow off-screen)
    sh = shell.Shell.__new__(shell.Shell)
    QtCore.QObject.__init__(sh)
    sh.cfg, sh.current_app = {"new_part_datum": True}, {"id": "modeling"}
    sh.mw, sh._known_docs, sh._waiting_docs = mw, set(App.listDocuments()), {}

    def wait(ticks=3):
        """The shell's timer: watch for new routes and tiles, then template. No event processing: the
        off-screen 3D view cannot be painted."""
        for _ in range(ticks):
            getattr(sh, "_watch_new_routes", lambda: None)()
            sh._new_part_template()

    wait()

    def made(route):
        """The types in the document that route makes, after the shell has had time to template it."""
        before = set(App.listDocuments())
        route()
        wait()
        new = [App.getDocument(n) for n in set(App.listDocuments()) - before]
        types = sorted(o.TypeId for d in new for o in d.Objects)
        for d in new:
            App.closeDocument(d.Name)
        wait()
        return len(new), types

    new_action = Gui.Command.get("Std_New").getAction()[0]
    count, types = made(new_action.trigger)
    check(count == 1 and "PartDesign::Body" in types, "the Std_New action gives a Body", (count, types))
    from nxstyle import ribbon
    count, types = made(lambda: ribbon.trigger("Std_New"))
    check("PartDesign::Body" in types, "so does the ribbon's and Quick Access's trigger", (count, types))

    count, types = made(lambda: App.newDocument("FromScript"))
    check(count == 1 and not types, "a script's document is left alone", (count, types))
    count, types = made(lambda: Gui.runCommand("Std_New"))
    check(count == 1 and not types, "and so is one a script makes with the command", (count, types))

    Gui.runCommand("Start_Start")
    wait()
    tiles = mw.findChildren(QtWidgets.QAbstractButton, "newFileButton")
    check(bool(tiles), "the Start page has its tiles")
    if tiles:
        labels = [" | ".join(x.text() for x in b.findChildren(QtWidgets.QLabel)) for b in tiles]
        empty = [b for b, text in zip(tiles, labels) if "empty" in text.lower()]
        check(len(empty) >= 1, "one of them is the empty file", labels)
        count, types = made(empty[0].click)
        check("PartDesign::Body" in types, "the Start page's empty file tile gives a Body", (count, types))


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
