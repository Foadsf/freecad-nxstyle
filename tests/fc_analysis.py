# SPDX-License-Identifier: LGPL-2.1-or-later
"""Measure, Measure Bodies and Clip Section on parts that are not at the origin (run with freecadcmd; not
part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_analysis.py

The roll-up and the section cap used a child's shape without its container's placement; the distance between
parallel faces vanished once the part was rotated; and Clip Section added objects to the document, which
dropped the redo history and were saved with it. There is no 3D view here: the section is added to a real
Coin scene graph behind a stand-in view. Prints one line per check, writes them to results.txt, exits
non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
from pivy import coin  # noqa: E402

sys.modules["FreeCADGui"] = types.SimpleNamespace()
from nxstyle import commands, measure_core  # noqa: E402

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


def near(a, b, tol=1e-6):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def box(container, name, l, w, h, at=(0, 0, 0)):
    o = container.newObject("Part::Box", name)
    o.Length, o.Width, o.Height = l, w, h
    o.Placement.Base = App.Vector(*at)
    return o


def measured():
    for kind in ("App::Part", "Assembly::AssemblyObject"):
        doc = App.newDocument("Roll")
        holder = doc.addObject(kind, "Holder")
        holder.Placement = App.Placement(App.Vector(100, 20, 0), App.Rotation(App.Vector(0, 0, 1), 90))
        a = box(holder, "A", 10, 2, 2)
        folder = holder.newObject("App::DocumentObjectGroup", "Folder")
        box(folder, "B", 10, 2, 2, (0, 0, 10))
        doc.recompute()
        _text, rows = commands.measure_bodies([holder])
        check(len(rows) == 2, f"{kind}: two bodies are measured", [r["object"] for r in rows])
        coms = sorted(tuple(round(v, 6) for v in r["com"]) for r in rows)
        check(coms == [(99.0, 25.0, 1.0), (99.0, 25.0, 11.0)], f"{kind}: each centre is where the part is", coms)
        roll = commands.last_measure_rollup
        check(roll is not None and near(roll["com"], (99.0, 25.0, 6.0)), f"{kind}: the roll-up centre of mass",
              roll and roll["com"])
        # the long axis lies along Y after the turn, so the moment about Y is the small one
        inertia = rows[0]["inertia"]
        check(inertia[1][1] < inertia[0][0], f"{kind}: the inertia tensor is turned with the part", inertia)
        _text, rows = commands.measure_bodies([a])
        check(near(rows[0]["com"], (99.0, 25.0, 1.0)), f"{kind}: a child picked by itself", rows[0]["com"])
        App.closeDocument(doc.Name)


def distances():
    doc = App.newDocument("Gap")
    plate = doc.addObject("Part::Box", "Plate")
    plate.Length, plate.Width, plate.Height = 10, 20, 7
    missed = []
    for angle in range(1, 180, 7):
        plate.Placement = App.Placement(App.Vector(3, 5, 11), App.Rotation(App.Vector(1, 2, 3), angle))
        doc.recompute()
        faces = plate.Shape.Faces
        rows = measure_core.infer([commands._descriptor(faces[4]), commands._descriptor(faces[5])])
        got = [v for label, v, _u in rows if label == "Distance (plane to plane)"]
        if not got or abs(got[0] - 7) > 1e-6:
            missed.append((angle, got))
    check(not missed, "opposite faces of a rotated plate give their distance", missed[:6])
    App.closeDocument(doc.Name)


class View:
    """The calls apply_clip_section makes on a 3D view, over a real scene graph."""

    def __init__(self):
        self.root = coin.SoSeparator()
        self.root.ref()
        self.plane = None

    def hasClippingPlane(self):
        return self.plane is not None

    def toggleClippingPlane(self, toggle, before_editing, no_manip, placement=None):
        self.plane = None if self.plane is not None and toggle <= 0 else (placement if toggle else self.plane)

    def getSceneGraph(self):
        return self.root


def bounds(node):
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(100, 100))
    action.apply(node)
    b = action.getBoundingBox()
    if b.isEmpty():
        return None
    return tuple(round(v, 4) for v in b.getMin().getValue()) + tuple(round(v, 4) for v in b.getMax().getValue())


def section():
    doc = App.newDocument("Cut")
    doc.UndoMode = 1
    holder = doc.addObject("App::Part", "Holder")
    holder.Placement.Base = App.Vector(100, 0, 0)
    doc.openTransaction("make")
    box(holder, "A", 10, 20, 30)
    doc.commitTransaction()
    doc.recompute()
    doc.openTransaction("change")
    doc.getObject("A").Height = 40
    doc.commitTransaction()
    doc.undo()
    doc.recompute()
    before = (len(doc.Objects), doc.UndoCount, doc.RedoCount)
    view = View()
    commands._view3d = lambda: view
    commands.display_objects = lambda d: [o for o in d.Objects if o.isDerivedFrom("App::GeoFeature")]
    check(commands.apply_clip_section((0, 0, 5), (0, 0, 1)), "the section is applied")
    after = (len(doc.Objects), doc.UndoCount, doc.RedoCount)
    check(after == before, "the document keeps its objects, undo and redo", f"{before} -> {after}")
    check(bounds(view.root) == (100, 0, 5, 110, 20, 5), "the cap is drawn where the part is", bounds(view.root))
    commands.apply_clip_section((0, 0, 15), (0, 0, 1))
    check(bounds(view.root) == (100, 0, 15, 110, 20, 15), "applying again moves it, without a second one",
          (bounds(view.root), view.root.getNumChildren()))
    commands.clear_clip_section()
    check(view.root.getNumChildren() == 0 and view.plane is None, "closing removes the plane and the cap")
    check((len(doc.Objects), doc.UndoCount, doc.RedoCount) == before, "and still leaves the document alone")
    App.closeDocument(doc.Name)


def main():
    for part in (measured, distances, section):
        try:
            part()
        except Exception:
            check(False, f"{part.__name__} ran", traceback.format_exc())


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
