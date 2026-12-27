# SPDX-License-Identifier: LGPL-2.1-or-later
"""Trigonometry on spreadsheet parameters goes into parametric STEP and comes back with the same value (run
with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_trig_export.py

The model keeps angles in radians. A variable inside sin, cos or tan was always multiplied by pi/180, though
an angle parameter is already radians. Each expression is compared with FreeCAD's own value: the exported
model's, and the one FreeCAD gets from the expression written back on import. Prints one line per check,
writes them to results.txt, exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import parametric, parametric_fc  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []

CASES = [
    "sin(Parameters.a) * 100 mm",                        # an angle parameter
    "100 mm * cos(Parameters.a)",
    "100 mm * tan(Parameters.a)",
    "sin(Parameters.a + 30 deg) * 100 mm",               # mixed with a written angle
    "sin(90 deg - Parameters.a) * 100 mm",
    "sin(Parameters.a * 2) * 100 mm",
    "cos(Parameters.a / Parameters.n) * 100 mm",
    "sin(Parameters.a + Parameters.n * 1 deg) * 100 mm",
    "sin(Parameters.n) * 100 mm",                        # a plain number: degrees
    "sin(2 * Parameters.n + 15) * 100 mm",
    "sin(Parameters.n * 2 deg) * 100 mm",
    "sin(Parameters.a / 1 deg) * 100 mm",                # an angle turned back into a plain number
    "sin(30 + 15) * 100 mm",
    "sin(asin(0.5) + Parameters.a) * 100 mm",
]


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def main():
    doc = App.newDocument("Trig")
    sheet = doc.addObject("Spreadsheet::Sheet", "Parameters")
    for cell, alias, value in (("A1", "a", "30 deg"), ("A2", "n", "15")):
        sheet.set(cell, value)
        sheet.setAlias(cell, alias)
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    params, aliases = parametric_fc.parameters(doc)
    env = {p["name"]: math.radians(p["value"]) if p["unit"] == "deg" else p["value"] for p in params}

    def value():
        doc.recompute()
        return box.Length.Value

    for text in CASES:
        try:
            box.setExpression("Length", text)
            want = value()
            tree = parametric_fc.expression_from_fc(text, aliases)
            got = parametric.expr_eval(tree, env)
            check(abs(got - want) < 1e-6, f"exported: {text}", f"{got} for {want}")
            box.setExpression("Length", None)
            box.Length = 1
            notes = []
            parametric_fc._set_expr(box, "Length", tree, notes)
            back = value()
            check(not notes and abs(back - want) < 1e-6, f"imported: {text}",
                  f"{back} for {want}, from {dict(box.ExpressionEngine).get('Length')} {notes}")
            box.setExpression("Length", None)
        except Exception as e:
            check(False, text, f"{type(e).__name__}: {e}")


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
