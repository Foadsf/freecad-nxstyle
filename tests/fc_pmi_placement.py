# SPDX-License-Identifier: LGPL-2.1-or-later
"""Placing PMI labels survives the label or its document going away (run with freecadcmd; not part of the
unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_pmi_placement.py

A label deleted while it was being placed made Esc raise, the session stayed, and every later placement
failed on cancelling it. Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import pmi_ui  # noqa: E402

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


def attempt(what, call):
    try:
        call()
        check(True, what)
    except Exception as e:
        check(False, what, f"{type(e).__name__}: {e}")


def note(doc, plate):
    obj = pmi_ui.create("Note", [(plate, "Face6")], doc, Text=["N"])
    doc.recompute()
    return obj


def main():
    for dragging in (False, True):
        state = "dragging" if dragging else "before the click"
        doc = App.newDocument("Place")
        doc.UndoMode = 1
        plate = doc.addObject("Part::Box", "Plate")
        doc.recompute()
        first, second = note(doc, plate), note(doc, plate)
        session = pmi_ui.start_placement(first)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        doc.removeObject(first.Name)
        attempt(f"deleted {state}: the next placement starts", lambda: pmi_ui.start_placement(second))
        check(pmi_ui.placement["session"] is not session, f"deleted {state}: the old session is gone")
        check(not doc.HasPendingTransaction, f"deleted {state}: no transaction is left open")
        pmi_ui.placement["session"] = None

        third = note(doc, plate)
        session = pmi_ui.start_placement(third)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        doc.removeObject(third.Name)
        attempt(f"deleted {state}: the release that follows is quiet",
                lambda: session.release(App.Vector(6, 6, 30)))
        pmi_ui.placement["session"] = None

        session = pmi_ui.start_placement(second)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        App.closeDocument(doc.Name)
        attempt(f"document closed {state}: Esc is quiet", session.cancel)
        check(pmi_ui.placement["session"] is None, f"document closed {state}: the session is gone")
        pmi_ui.placement["session"] = None


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
