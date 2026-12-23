# SPDX-License-Identifier: LGPL-2.1-or-later
"""A key unbound in Customise does not come back after a restart (run with freecadcmd, which gets an
off-screen main window for FreeCAD's commands; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_shortcuts.py

FreeCAD stores a key set on a command in its Shortcut preferences and gives it back at the next start.
Unbinding cleared only the action, so the stored key stayed. Prints one line per check, writes them to
results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
import types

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
    from nxstyle import shortcuts
    stored = App.ParamGet("User parameter:BaseApp/Preferences/Shortcut")
    command = Gui.Command.get("Std_SaveAs")
    stored.RemString("Std_SaveAs")                        # a run before may have left one
    command.resetShortcut()
    factory = command.getShortcut()
    shell = types.SimpleNamespace()
    shortcuts.apply(shell, {})
    check(stored.GetString("Std_SaveAs", "") == "Ctrl+Shift+A", "the NX key is stored by FreeCAD",
          stored.GetString("Std_SaveAs", ""))
    shortcuts.apply(shell, {"Save As": ""})
    check(stored.GetString("Std_SaveAs", "") != "Ctrl+Shift+A", "unbinding takes it out of the stored keys",
          stored.GetString("Std_SaveAs", ""))
    check(command.getShortcut() == factory, "and the command has its own key again",
          (command.getShortcut(), factory))
    shortcuts.apply(shell, {"Save As": "Ctrl+Alt+Shift+F9"})
    check(stored.GetString("Std_SaveAs", '') == "Ctrl+Alt+Shift+F9", "a key of the user's own is stored",
          (stored.GetString("Std_SaveAs", ''), command.getShortcut()))
    shortcuts.apply(shell, {"Save As": ""})
    check(stored.GetString("Std_SaveAs", "") != "Ctrl+Alt+Shift+F9", "a key of the user's own, unbound, goes too",
          stored.GetString("Std_SaveAs", ""))
    stored.SetString("Std_SaveAs", "Ctrl+Alt+J")           # set by the user in FreeCAD itself
    shortcuts.apply(shell, {"Save As": ""})
    check(stored.GetString("Std_SaveAs", "") == "Ctrl+Alt+J", "a key NX-Style did not set is left alone",
          stored.GetString("Std_SaveAs", ""))


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
