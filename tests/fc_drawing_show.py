# SPDX-License-Identifier: LGPL-2.1-or-later
"""A drawing dimension that was hidden and is shown again is drawn whole: text, lines and arrowheads. Needs the window:

    python launch_nx.py --run tests/fc_drawing_show.py --env NXSTYLE_OUT=folder

FreeCAD's own Hide and Show leave the text and lines hidden on the sheet; NX-Style's Show (Ctrl+Shift+K) and Show All
draw them again. Prints one line per check and writes them to results.txt; exits non-zero when one fails.
"""

import glob
import os
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui

from nxstyle.qt import QtWidgets
from nxstyle.tutorial import qtest

OUT = os.environ.get("NXSTYLE_OUT") or os.getcwd()
os.makedirs(OUT, exist_ok=True)
results = []


def check(ok, what, detail=""):
    results.append(f"{'PASS' if ok else 'FAIL'} {what}" + (f" ({detail})" if detail else ""))
    print(results[-1], flush=True)


def wait(ms=700):
    qtest().qWait(ms)


def sheet():
    views = [v for v in Gui.getMainWindow().findChildren(QtWidgets.QGraphicsView) if v.scene() is not None]
    return max(views, key=lambda v: len(v.scene().items()))


def drawn():
    """What the sheet draws: the number of its visible items."""
    return sum(i.isVisible() for i in sheet().scene().items())


def main():
    from nxstyle import shell
    doc = App.newDocument("DrawingShow")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 80, 40, 20
    doc.recompute()
    shell._shell.switch_application("drafting")
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = sorted(glob.glob(os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", "**",
                                                      "A4_L*.svg"), recursive=True))[0]
    page.Template = template
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source, view.Direction, view.X, view.Y = [box], App.Vector(0, -1, 0), 150, 120
    doc.recompute()
    page.ViewObject.show()
    wait(2000)
    dims = []
    for i in range(2):
        edge = view.getEdgeByIndex(i).BoundBox
        flat = edge.XLength > edge.YLength
        d = doc.addObject("TechDraw::DrawViewDimension", "Dimension")
        d.Type = "DistanceX" if flat else "DistanceY"
        d.References2D = [(view, f"Edge{i}")]
        page.addView(d)
        d.X, d.Y = (0, 25) if flat else (55, 0)
        dims.append(d)
    doc.recompute()
    wait(1500)
    whole = drawn()

    def pick():
        Gui.Selection.clearSelection()
        for d in dims:
            Gui.Selection.addSelection(doc.Name, d.Name)

    for show in ("NXStyle_Show", "NXStyle_ShowAll"):
        pick()
        Gui.runCommand("NXStyle_Hide")
        wait()
        hidden = drawn()
        check(hidden < whole and not any(d.ViewObject.Visibility for d in dims), "Hide takes both dimensions away",
              f"{hidden} of {whole} items drawn")
        pick()
        Gui.runCommand(show)
        wait()
        Gui.Selection.clearSelection()
        wait()
        check(drawn() == whole, f"{show}: both drawn whole again", f"{drawn()} of {whole} items drawn")
        for d in dims:
            d.touch()
        doc.recompute()
        wait()
        check(drawn() == whole, f"{show}: whole after a recompute too", f"{drawn()} of {whole} items drawn")
        sheet().grab().save(os.path.join(OUT, f"{show}.png"))


try:
    main()
except Exception:
    check(False, "the script ran to its end", traceback.format_exc().strip().splitlines()[-1])
failed = sum(r.startswith("FAIL") for r in results)
results.append(f"{failed} failure(s)")
with open(os.path.join(OUT, "results.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(results) + "\n")
print(results[-1], flush=True)
if failed:
    sys.exit(1)