# SPDX-License-Identifier: LGPL-2.1-or-later
"""A clearance set analysed by the earlier version is not out of date until a part changes (run with
freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_clearance_upgrade.py

The stored fingerprint gained the area, centre of mass and topology counts, so every saved set read "out of
date" after an upgrade. Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import json
import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import clearance  # noqa: E402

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


def earlier(objs):
    """The fingerprint as the earlier version stored it: volume and bounding box."""
    out = {}
    for o in objs:
        s = clearance.solid_of(o)
        b = s.BoundBox
        out[o.Name] = [round(s.Volume, 4)] + [round(v, 5) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]
    return out


def main():
    doc = App.newDocument("Upgrade")
    a, b = doc.addObject("Part::Box", "A"), doc.addObject("Part::Box", "B")
    b.Placement.Base = App.Vector(15, 0, 0)
    doc.recompute()
    cset = clearance.create(doc, [a, b])
    clearance.perform(cset)
    check(not clearance.is_stale(cset), "a set just analysed is current")
    cset.Fingerprint = json.dumps(earlier([a, b]), sort_keys=True)
    check(not clearance.is_stale(cset), "one the earlier version analysed is current too")
    b.Placement.Base = App.Vector(16, 0, 0)
    doc.recompute()
    check(clearance.is_stale(cset), "and out of date once a part moves")


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
