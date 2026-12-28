# SPDX-License-Identifier: LGPL-2.1-or-later
"""The sample parts of the Examples groups, on real solids (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_samples.py

Every part is one valid solid; the bearing flange has the volume of its sizes; the guide wheel goes together with
the constraints of tutorial BI, nothing overlaps, and the exploded view puts everything back. Prints one line per
check, writes them to results.txt, exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import samples  # noqa: E402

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


def solid(label, shape):
    check(len(shape.Solids) == 1 and shape.isValid(), f"{label} is one valid solid",
          f"{len(shape.Solids)} solids, valid {shape.isValid()}")


def flange():
    body = samples.bearing_flange()
    solid("bearing flange", body.Shape)
    d = samples.FLANGE
    disc = lambda dia, h: math.pi * dia ** 2 / 4 * h                                  # noqa: E731
    plain = disc(d["plate"], d["thick"]) + disc(d["boss"], d["height"] - d["thick"]) - disc(d["bore"], d["height"]) \
        - 6 * disc(d["hole"], d["thick"])
    r, c, b = 4.0, 1.5, d["boss"] / 2
    # Pappus: the blend's section r^2 (1 - pi/4), its centroid 0.2234 r off the corner; the chamfer's c^2/2, c/3 in
    blend = r * r * (1 - math.pi / 4) * 2 * math.pi * (b + 0.22337 * r)
    lead = c * c / 2 * 2 * math.pi * (b - c / 3)
    want = plain + blend - lead
    # the blend runs into the bolt holes' edges nowhere: 40 - 4.5 = 35.5 > 28 + 4
    check(abs(body.Shape.Volume - want) < 1e-3 * want, "bearing flange: volume of its sizes",
          f"{body.Shape.Volume:.1f}, expected {want:.1f}")
    App.closeDocument(body.Document.Name)


def wheel():
    from nxstyle import assembly_host as host
    asm, c = samples.guide_wheel()
    doc = asm.Document
    for name, comp in c.items():
        solid(name, Part.getShape(comp))

    def find(comp, test):
        for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1):
            if test(f):
                return f"Face{i}"
        raise RuntimeError(f"{comp.Label}: no such face")

    def cyl(r, near=None):
        return lambda f: isinstance(f.Surface, Part.Cylinder) and abs(f.Surface.Radius - r) < 1e-6 and \
            (near is None or near(f.CenterOfMass))

    def flat(axis, at):
        return lambda f: isinstance(f.Surface, Part.Plane) and abs(getattr(f.normalAt(0, 0), axis)) > 0.999 and \
            abs(getattr(f.CenterOfMass, axis) - at) < 1e-6
    d = samples.WHEEL
    axle, bush = d["axle"] / 2, d["bush"] / 2
    ear = d["gap"] / 2 + d["ear"]
    half = d["wheel"] / 2

    def fit(a, sa, b, sb, seat_a, seat_b):
        made, notes = host.apply_fit(doc, asm, a, sa, b, sb, seat_a, seat_b)
        check(len(made) == 2, f"Fit {a.Label} - {b.Label} with its seat", "; ".join(notes))
    host.fix_component(doc, asm, c["Bracket"])
    fit(c["Axle"], find(c["Axle"], cyl(axle)), c["Bracket"], find(c["Bracket"], cyl(axle, lambda p: p.y < 0)),
        find(c["Axle"], flat("z", 0.0)), find(c["Bracket"], flat("y", -ear)))
    fit(c["Bush"], find(c["Bush"], cyl(bush)), c["Wheel"], find(c["Wheel"], cyl(bush)),
        find(c["Bush"], flat("z", 0.0)), find(c["Wheel"], flat("x", -half)))
    fit(c["Second Bush"], find(c["Second Bush"], cyl(bush)), c["Wheel"], find(c["Wheel"], cyl(bush)),
        find(c["Second Bush"], flat("z", 0.0)), find(c["Wheel"], flat("x", half)))
    t = (d["gap"] - d["wheel"]) / 2
    made, notes = host.apply_fit(doc, asm, c["Wheel"], find(c["Wheel"], cyl(bush)), c["Axle"],
                                 find(c["Axle"], cyl(axle)))
    check(len(made) == 1, "Fit Wheel - Axle", "; ".join(notes))
    joint, notes = host.apply_touch_align(doc, asm, c["Bush"], find(c["Bush"], flat("z", -t)), c["Bracket"],
                                          find(c["Bracket"], flat("y", -d["gap"] / 2)), "touch")
    check(joint is not None, "Touch Bush - Bracket", "; ".join(notes))
    fit(c["Cap Nut"], find(c["Cap Nut"], cyl(axle)), c["Bracket"], find(c["Bracket"], cyl(axle, lambda p: p.y > 0)),
        find(c["Cap Nut"], flat("z", 0.0)), find(c["Bracket"], flat("y", ear)))
    doc.recompute()
    boxes = {n: Part.getShape(x).BoundBox for n, x in c.items()}
    at = {n: tuple(round(v, 3) for v in (b.Center.x, b.Center.y, b.Center.z)) for n, b in boxes.items()}
    check(abs(at["Wheel"][1]) < 1e-3 and abs(at["Wheel"][2] - d["axis"]) < 1e-3 and at["Cap Nut"][1] > ear,
          "the wheel hangs in the middle of the bracket, the nut outside it", str(at))
    names = list(c)
    clash = [(a, b, round(Part.getShape(c[a]).common(Part.getShape(c[b])).Volume, 3)) for i, a in enumerate(names)
             for b in names[i + 1:]]
    check(all(v < 1e-3 for _, _, v in clash), "no two parts overlap", str([x for x in clash if x[2] >= 1e-3]))
    apart(doc, asm, c)
    doc.saveAs(os.path.join(OUT, "GuideWheel.FCStd"))


def apart(doc, asm, c):
    """Tutorial BI's exploded view, move by move, and back."""
    from nxstyle import assembly_host as host
    way = {"Y": (0, 1, 0), "Z": (0, 0, 1)}
    home = {n: x.Placement.Base for n, x in c.items()}
    steps = [[(c[n], tuple(d * v for v in way[axis])) for n in names] for names, axis, d in samples.APART]
    view, notes = host.exploded_create(doc, asm, steps[0])
    for more in steps[1:]:
        ok, notes = host.exploded_extend(doc, view, more)
        check(ok, "a further move is saved in the exploded view", "; ".join(notes))
    host.exploded_apply(doc, view, True)
    gone = {n: tuple(round(v, 3) for v in x.Placement.Base - home[n]) for n, x in c.items()}
    check(gone["Bush"] == (0, -45, 95) and gone["Second Bush"] == (0, 45, 95) and gone["Bracket"] == (0, 0, 0),
          "the moves of a part add up", str(gone))
    lines = doc.getObject(view.Name + "Tracelines").Shape
    check(len(lines.Edges) == 7, "one traceline for each move", str(len(lines.Edges)))
    shape = host.exploded_shape(doc, asm, view).BoundBox
    host.exploded_apply(doc, view, False)
    check(all((x.Placement.Base - home[n]).Length < 1e-6 for n, x in c.items()), "Restore puts every part back")
    again = host.exploded_shape(doc, asm, view).BoundBox
    check(abs(shape.ZMax - again.ZMax) < 1e-6 and abs(shape.YMin - again.YMin) < 1e-6,
          "a drawing of the view shows the same, exploded or not", f"{shape} {again}")


def main():
    flange()
    wheel()


try:
    main()
except Exception:
    check(False, "no exception", traceback.format_exc())
print(f"{len(failures)} failure(s)")
sys.stdout.flush()
os._exit(1 if failures else 0)
