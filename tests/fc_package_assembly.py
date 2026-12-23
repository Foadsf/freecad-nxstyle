# SPDX-License-Identifier: LGPL-2.1-or-later
"""The PMI STEP of an assembly holds every component where it is (run with freecadcmd; needs pythonocc; not
part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_package_assembly.py

The assembly is moved to x 100 and holds a box of its own, a box in an App::Part, one in a folder, one in a
sub-assembly, a link to a box outside it, a hidden component and a surface with no solid. The folder's box
and the sub-assembly's went into the STEP twice, and the surface was dropped without a word. Prints one line per check, writes them
to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import ap242, package_ui, pmi_ui  # noqa: E402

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


def box(where, name, size, at):
    o = where.newObject("Part::Box", name) if hasattr(where, "newObject") else where.addObject("Part::Box", name)
    o.Length = o.Width = o.Height = size
    o.Placement.Base = App.Vector(*at)
    return o


def main():
    check(ap242.available(), "pythonocc is there")
    doc = App.newDocument("Pack")
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.Placement.Base = App.Vector(100, 0, 0)
    own = box(asm, "Own", 10, (0, 0, 0))
    sub = asm.newObject("App::Part", "SubPart")
    sub.Placement.Base = App.Vector(0, 50, 0)
    box(sub, "Nested", 5, (0, 0, 0))
    outside = box(doc, "Outside", 4, (0, 0, 0))
    link = asm.newObject("App::Link", "Link")
    link.LinkedObject = outside
    link.LinkPlacement = App.Placement(App.Vector(0, 0, 70), App.Rotation())
    box(asm, "Hidden", 3, (30, 0, 0)).Visibility = False
    skin = asm.newObject("Part::Feature", "Skin")
    skin.Shape = Part.makePlane(2, 2, App.Vector(0, 90, 0))
    folder = asm.newObject("App::DocumentObjectGroup", "Folder")
    box(folder, "InFolder", 6, (0, 0, 20))
    inner = asm.newObject("Assembly::AssemblyObject", "Inner")
    inner.Placement.Base = App.Vector(0, 0, 40)
    box(inner, "Deep", 7, (0, 0, 0))
    doc.recompute()
    pmi_ui.create("Datum Feature", [(own, "Face6")], doc, Letter="A")
    doc.recompute()
    path = os.path.join(OUT, "assembly.step")
    got = package_ui.export_step_pmi(doc, package_ui.solids(doc), path)
    check(got is not None, "the assembly is written with its PMI")
    solids = Part.read(path).Solids
    at = sorted((round(s.BoundBox.XMin), round(s.BoundBox.YMin), round(s.BoundBox.ZMin), round(s.Volume))
                for s in solids)
    want = sorted([(100, 0, 0, 1000), (100, 50, 0, 125), (100, 0, 70, 64), (130, 0, 0, 27),
                   (100, 0, 20, 216), (100, 0, 40, 343)])
    check(at == want, "every solid component is written once, where the assembly puts it", f"{at}")
    problems = got[2]
    check(any("Skin" in p for p in problems), "a component without a solid is itemised", problems)
    check(not any("not on an exported solid" in p for p in problems), "the PMI face is found", problems)


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
