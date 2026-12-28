# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automatic PMI placement on real solids (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_pmi_arrange.py

A flanged bush and a drilled plate get their datums, sizes and frames one by one, as a user makes them. The labels
must stand clear of the part and of each other, no leader may cross another, a frame must hang under the size of its
hole and a length must be drawn between extension lines. Then: a label the user moved stays put and takes its stack
along, PMI > Arrange Labels takes it back, a saved file opens with every label where it was, and an imported STEP file
is arranged too. Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import pmi_draw, pmi_layout, pmi_ui  # noqa: E402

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


def face(obj, test):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if test(f):
            return obj, f"Face{i}"
    raise RuntimeError("no such face")


def cyl(radius):
    return lambda f: isinstance(f.Surface, Part.Cylinder) and abs(f.Surface.Radius - radius) < 1e-6


def flat(at, axis="z"):
    return lambda f: isinstance(f.Surface, Part.Plane) and abs(getattr(f.CenterOfMass, axis) - at) < 1e-6 and \
        getattr(f.BoundBox, axis.upper() + "Length") < 1e-6


def bush():
    doc = App.newDocument("Bush")
    o = doc.addObject("Part::Feature", "Bush")
    o.Shape = Part.makeCylinder(20, 8).fuse(Part.makeCylinder(12.5, 38)).removeSplitter().cut(
        Part.makeCylinder(8, 38))
    doc.recompute()
    od, bore, top = face(o, cyl(12.5)), face(o, cyl(8)), face(o, flat(38))
    low, shoulder = face(o, flat(0)), face(o, flat(8))
    make = pmi_ui.create
    make("Dimension", [od], doc, DimensionType="Diameter", Fit="k6")
    make("Datum Feature", [od], doc, Letter="A")
    make("Datum Feature", [shoulder], doc, Letter="B")
    make("Dimension", [bore], doc, DimensionType="Diameter", Fit="H7")
    make("Feature Control Frame", [bore], doc, Characteristic="Concentricity", Tolerance=0.02, ZoneDiameter=True,
         DatumReferences=["A"])
    make("Dimension", [shoulder, top], doc, DimensionType="Distance")
    make("Dimension", [low, shoulder], doc, DimensionType="Distance")
    return doc


def plate():
    doc = App.newDocument("Plate")
    s = Part.makeBox(100, 70, 12)
    for x in (15, 85):
        for y in (15, 55):
            s = s.cut(Part.makeCylinder(4, 12, App.Vector(x, y, 0)))
    o = doc.addObject("Part::Feature", "Plate")
    o.Shape = s.cut(Part.makeCylinder(12, 12, App.Vector(50, 35, 0)))
    doc.recompute()
    a, b, c = face(o, flat(0)), face(o, flat(0, "y")), face(o, flat(0, "x"))
    holes = [(o, f"Face{i}") for i, f in enumerate(o.Shape.Faces, 1) if cyl(4)(f)]
    make = pmi_ui.create
    for letter, pick in zip("ABC", (a, b, c)):
        make("Datum Feature", [pick], doc, Letter=letter)
    make("Dimension", holes, doc, DimensionType="Diameter", Quantity=4, Fit="H11")
    make("Feature Control Frame", holes, doc, Characteristic="Position", Tolerance=0.2, ZoneDiameter=True,
         DatumReferences=["A", "B", "C"])
    make("Dimension", [a, face(o, flat(12))], doc, DimensionType="Distance")
    make("Dimension", [c, face(o, flat(100, "x"))], doc, DimensionType="Distance")
    make("Dimension", [b, face(o, flat(70, "y"))], doc, DimensionType="Distance")
    return doc


def shaft():
    doc = App.newDocument("Shaft")
    x = App.Vector(1, 0, 0)
    o = doc.addObject("Part::Feature", "Shaft")
    o.Shape = Part.makeCylinder(12, 60, App.Vector(), x).fuse(
        Part.makeCylinder(18, 14, App.Vector(60, 0, 0), x)).removeSplitter()
    doc.recompute()
    journal, left, right = face(o, cyl(12)), face(o, flat(0, "x")), face(o, flat(74, "x"))
    make = pmi_ui.create
    make("Dimension", [journal], doc, DimensionType="Diameter", Fit="g6")
    make("Datum Feature", [journal], doc, Letter="A")
    make("Datum Feature", [left], doc, Letter="B")
    make("Feature Control Frame", [right], doc, Characteristic="Perpendicularity", Tolerance=0.02,
         DatumReferences=["A"])
    make("Dimension", [left, right], doc, DimensionType="Distance")
    return doc


def flange():
    """The bearing flange of the examples, annotated in the order of tutorial BJ."""
    from nxstyle import samples
    d = samples.FLANGE
    o = samples.bearing_flange()
    doc = o.Document
    under, top, plate_top = face(o, flat(0)), face(o, flat(d["height"])), face(o, flat(d["thick"]))
    bore, boss, hole = (face(o, cyl(d[k] / 2)) for k in ("bore", "boss", "hole"))
    make = pmi_ui.create
    make("Datum Feature", [under], doc, Letter="A")
    make("Feature Control Frame", [under], doc, Characteristic="Flatness", Tolerance=0.03)
    make("Dimension", [bore], doc, DimensionType="Diameter", Fit="H7", Envelope=True)
    make("Datum Feature", [bore], doc, Letter="B")
    make("Feature Control Frame", [bore], doc, Characteristic="Perpendicularity", Tolerance=0.02, ZoneDiameter=True,
         DatumReferences=["A"])
    make("Dimension", [boss], doc, DimensionType="Diameter", Fit="h8")
    make("Feature Control Frame", [boss], doc, Characteristic="Circular Runout", Tolerance=0.05, DatumReferences=["B"])
    make("Dimension", [hole], doc, DimensionType="Diameter", Fit="H13", Quantity=6)
    make("Feature Control Frame", [hole], doc, Characteristic="Position", Tolerance=0.2, ZoneDiameter=True,
         DatumReferences=["A", "B"])
    make("Dimension", [under, top], doc, DimensionType="Distance", UpperDeviation=0.1, LowerDeviation=0.1)
    make("Dimension", [under, plate_top], doc, DimensionType="Distance", UpperDeviation=0.05, LowerDeviation=0.05)
    return doc


def turbine():
    """A tapered hub along X with five blades, its diameters in the Right model view, as in tutorial BA."""
    from nxstyle import pmi_views
    doc = App.newDocument("Turbine")
    x = App.Vector(1, 0, 0)
    s = Part.makeCone(10, 18, 40, App.Vector(-40, 0, 0), x)
    for i in range(5):
        blade = Part.makeBox(34, 3, 40, App.Vector(-37, -1.5, 0))
        blade.rotate(App.Vector(), x, 72 * i)
        s = s.fuse(blade)
    o = doc.addObject("Part::Feature", "Turbine")
    o.Shape = s.cut(Part.makeCylinder(5, 32, App.Vector(-32, 0, 0), x)).cut(
        Part.makeCylinder(1.5, 40, App.Vector(-40, 0, 0), x))
    doc.recompute()
    pmi_ui.activate(pmi_ui.make_view(doc, "Right", *pmi_views.STANDARD["Right"]))

    def rim(at, radius):
        return o, next(f"Edge{i}" for i, e in enumerate(o.Shape.Edges, 1) if isinstance(e.Curve, Part.Circle)
                       and abs(e.Curve.Radius - radius) < 1e-6 and abs(e.Curve.Center.x - at) < 1e-6)
    for pick in (rim(0, 18), rim(-40, 10), face(o, cyl(5)), face(o, cyl(1.5))):
        pmi_ui.create("Dimension", [pick], doc, DimensionType="Diameter")
    return doc


def clear_of_part(doc, what):
    """In FreeCAD's isometric and trimetric views no label is drawn over the part, or behind it."""
    from nxstyle import pmi_views
    parts = pmi_ui.solids(doc)
    for name in ("Trimetric", "Isometric"):
        look, faults = App.Vector(*pmi_views.STANDARD[name][0]), []
        for n, (s, plane, _, _) in drawn(doc).items():
            (w, tall), c = s["size"], s["label"]
            grid = [c + plane.r * (x * w / 2) + plane.u * (y * tall / 2) for x in (-1, 0, 1) for y in (-1, 0, 1)]
            if any(p.distToShape(Part.makeLine(q - look * 1000, q + look * 1000))[0] < 1e-6 for q in grid for p in parts):
                faults.append(n)
        check(not faults, f"{what}: labels beside the part in the {name} view", ", ".join(faults))


def drawn(doc):
    """{name: (scene, plane, label rectangle, leader and dimension segments)} in each label's own plane."""
    out = {}
    for p in pmi_ui.all_pmi(doc):
        s = pmi_draw.scene(p)
        if s is None:
            out[p.Name] = None
            continue
        plane = s["plane"]
        rect = pmi_layout.rect_at(plane.flat(s["label"]), s["size"])
        lines = [[plane.flat(q) for q in line] for line in s["lines"]]
        out[p.Name] = (s, plane, rect, [(a[i], a[i + 1]) for a in lines for i in range(len(a) - 1)])
    return out


def clean(doc, what):
    seen = drawn(doc)
    check(all(seen.values()), f"{what}: every label has a place", str([n for n, d in seen.items() if d is None]))
    faults, names = [], sorted(n for n, d in seen.items() if d)
    for i, a in enumerate(names):
        _, plane, rect, legs = seen[a]
        box = pmi_draw.flat_box(doc, plane)[0]
        if pmi_layout.overlap(rect, box):
            faults.append(f"{a} lies over the part")
        for b in names[i + 1:]:
            if seen[b][1].key != plane.key:
                continue
            if pmi_layout.overlap(rect, seen[b][2]):
                faults.append(f"{a} and {b} overlap")
            both = all(doc.getObject(n).PMIType == "Dimension" and doc.getObject(n).DimensionType == "Distance"
                       for n in (a, b))
            if not both and any(pmi_layout.crossing(*p, *q) for p in legs for q in seen[b][3]):
                faults.append(f"the lines of {a} and {b} cross")
    check(not faults, f"{what}: labels clear of the part and each other, no crossing leaders", "; ".join(faults))
    for p in pmi_ui.all_pmi(doc):
        if p.PMIType == "Dimension" and p.DimensionType == "Distance":
            check(len(seen[p.Name][0]["fills"]) >= 2 and len(seen[p.Name][0]["lines"]) >= 3,
                  f"{what}: {p.Callout} is drawn between extension lines with two arrows")


def oblique(doc, what):
    """The labels of different planes, as FreeCAD's trimetric and isometric views show them, do not cover each other."""
    from nxstyle import pmi_views
    seen = {n: d for n, d in drawn(doc).items() if d}
    for name in ("Trimetric", "Isometric"):
        view = pmi_draw.Plane(*pmi_views.STANDARD[name])
        boxes = {}
        for n, (s, plane, _, _) in seen.items():
            (w, tall), c = s["size"], s["label"]
            boxes[n] = [view.flat(c + plane.r * (x * w / 2) + plane.u * (y * tall / 2))
                        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

        def apart(a, b):
            for poly in (a, b):
                for i in range(len(poly)):
                    e = pmi_layout.sub(poly[(i + 1) % len(poly)], poly[i])
                    n = (-e[1], e[0])
                    sa, sb = ([pmi_layout.dot(p, n) for p in q] for q in (a, b))
                    if max(sa) <= min(sb) + 1e-6 or max(sb) <= min(sa) + 1e-6:
                        return True
            return False
        names = sorted(boxes)
        faults = [f"{a} and {b}" for i, a in enumerate(names) for b in names[i + 1:]
                  if seen[a][1].key != seen[b][1].key and not apart(boxes[a], boxes[b])]
        check(not faults, f"{what}: labels of different planes do not cover each other in the {name} view", "; ".join(faults))
        faults = []
        for a in names:
            for b in names:
                poly = boxes[b]
                for line in seen[a][0]["lines"] if seen[a][1].key != seen[b][1].key else ():
                    pts = [view.flat(p) for p in line]
                    if any(not apart([p, q], poly) for p, q in zip(pts, pts[1:])):
                        faults.append(f"{a} over {b}")
                        break
        check(not faults, f"{what}: no leader runs over a label of another plane in the {name} view", "; ".join(faults))


def edge_on():
    """A label is neither drawn nor picked while its annotation plane is seen edge-on."""
    from pivy import coin
    root, camera = coin.SoSeparator(), coin.SoOrthographicCamera()          # looks along -Z
    camera.position.setValue(0, 0, 10)
    root.addChild(camera)
    root.addChild(pmi_ui.edge_on_switch(App.Vector(1, 0, 0)))
    label = coin.SoSwitch()
    label.whichChild = coin.SO_SWITCH_INHERIT
    label.addChild(coin.SoCube())
    root.addChild(label)

    def picked():
        action = coin.SoRayPickAction(coin.SbViewportRegion(100, 100))
        action.setPoint(coin.SbVec2s(50, 50))
        action.apply(root)
        return action.getPickedPoint() is not None
    check(not picked(), "a label seen edge-on is not there")
    camera.orientation.setValue(coin.SbVec3f(0, 1, 0), 0.5)
    camera.position.setValue(10 * 0.4794, 0, 10 * 0.8776)
    check(picked(), "a label seen at an angle is there")
    box = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(100, 100))
    box.apply(root)
    check(not box.getBoundingBox().isEmpty(), "a label counts for Fit from every side")


def frame_under_size(doc, what):
    frame = next(p for p in pmi_ui.all_pmi(doc) if p.PMIType == "Feature Control Frame")
    size = frame.StackedUnder
    check(size is not None and size.PMIType == "Dimension", f"{what}: the frame hangs under the size of its hole")
    return frame, size


def places(doc):
    return {p.Name: App.Vector(p.Anchor) + App.Vector(p.LabelOffset) for p in pmi_ui.all_pmi(doc)}


def farthest(a, b):
    return max((a[n] - b[n]).Length for n in a)


def main():
    edge_on()
    doc = bush()
    clean(doc, "bush")
    oblique(doc, "bush")
    frame, size = frame_under_size(doc, "bush")

    before = places(doc)
    pmi_ui.place_label(size, before[size.Name] + App.Vector(-15, 0, 12))
    after = places(doc)
    check(not size.AutoPlaced, "a label the user placed is no longer automatic")
    check(((after[frame.Name] - before[frame.Name]) - (after[size.Name] - before[size.Name])).Length < 1e-6,
          "its frame came along")
    pmi_ui.create("Datum Feature", [face(doc.getObject("Bush"), flat(0))], doc, Letter="C")
    check((places(doc)[size.Name] - after[size.Name]).Length < 1e-9, "a new label does not move the placed one")

    path = os.path.join(OUT, "arranged.FCStd")
    doc.saveAs(path)
    saved = places(doc)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path)
    doc.recompute()
    check(farthest(saved, places(doc)) < 1e-6, "a saved file opens with every label where it was")
    size = next(p for p in pmi_ui.all_pmi(doc) if not p.AutoPlaced)
    pmi_ui.arrange_labels(doc)
    check(size.AutoPlaced, "Arrange Labels takes a placed label back")
    clean(doc, "bush arranged again")
    App.closeDocument(doc.Name)

    doc = shaft()
    clean(doc, "shaft")
    oblique(doc, "shaft")
    size = next(p for p in pmi_ui.all_pmi(doc) if p.PMIType == "Dimension" and p.DimensionType == "Diameter")
    scene = pmi_draw.scene(size)
    label, w = scene["label"].x, scene["size"][0]
    check(scene["side"] == "left" and label + w / 2 < -11.0,
          "the journal's size is on the side without the collar, clear of the round end in an isometric view",
          f"{scene['side']} {label:.1f} {w:.1f}")
    App.closeDocument(doc.Name)

    doc = flange()
    clean(doc, "flange")
    oblique(doc, "flange")
    before = places(doc)
    pmi_ui.annotations(doc)                # an inspection plan numbers the labels, which makes them wider
    clean(doc, "flange with balloons")
    oblique(doc, "flange with balloons")
    pmi_draw.arrange(doc)
    after = places(doc)
    check(farthest(before, after) > 1.0, "the balloons made the labels move apart")
    pmi_draw.arrange(doc)
    check(farthest(after, places(doc)) < 1e-6, "laid out again, nothing moves")
    session = pmi_ui.PlacementSession(next(p for p in pmi_ui.all_pmi(doc) if p.Callout.startswith("40")))
    session.obj.LabelOffset = App.Vector(session.obj.LabelOffset) + App.Vector(9, 0, 0)       # a newer layout
    moved = places(doc)
    session.cancel()
    check(farthest(moved, places(doc)) < 1e-9, "a placement that ends without a click leaves the label where it is now")
    doc.saveAs(os.path.join(OUT, "flange.FCStd"))
    App.closeDocument(doc.Name)

    doc = turbine()
    clean(doc, "turbine in the Right view")
    clear_of_part(doc, "turbine in the Right view")
    App.closeDocument(doc.Name)

    doc = plate()
    clean(doc, "plate")
    oblique(doc, "plate")
    frame_under_size(doc, "plate")
    step = os.path.join(OUT, "plate.step")
    pmi_ui.export_step(doc, step)
    App.closeDocument(doc.Name)
    doc = App.newDocument("Imported")
    _, made, _ = pmi_ui.import_step(step, doc)
    check(len(made) >= 6, "the STEP file brings its PMI back", str(len(made)))
    clean(doc, "imported plate")


try:
    main()
except Exception:
    check(False, "no exception", traceback.format_exc())
print(f"{len(failures)} failure(s)")
sys.stdout.flush()
os._exit(1 if failures else 0)
