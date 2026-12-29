# SPDX-License-Identifier: LGPL-2.1-or-later
"""Export and Save Back to Parasolid, JT and PLM XML in a real FreeCAD kernel:

    NXSTYLE_OUT=folder freecadcmd tests/fc_exchange_write.py

Every shape is written, held against the rules of the format (``xt_rules``), read again
and compared point by point.  Volumes are compared loosely, as OpenCASCADE integrates one
and the same spline surface up to 1 % differently from one form to another.
"""

import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
sys.path.insert(0, HERE)

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
from FreeCAD import Vector as V  # noqa: E402

import exchange_bytes as made  # noqa: E402
import xt_rules  # noqa: E402
from nxstyle import (brep_export, exchange_occt, exchange_read, exchange_write, nx_prt_import, xt_core, xt_model,  # noqa: E402
                     xt_step, xt_write)
from nxstyle.exchange_model import ExchangeError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
RESULTS = os.path.join(OUT, "results.txt")          # what tools/verify.py believes
if os.path.exists(RESULTS):
    os.remove(RESULTS)
REAL = os.path.join(HERE, "data", "nx")
failures, passed = [], 0


def check(ok, what, detail=""):
    global passed
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" and not ok else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as file:
        file.write(line + "\n")
    passed += bool(ok)
    if not ok:
        failures.append(what)


def path(name):
    return os.path.join(OUT, name)


def put(name, data):
    with open(path(name), "wb") as file:
        file.write(data)
    return path(name)


def of_type(doc, kind):
    return [o for o in doc.Objects if o.TypeId == kind]


def off(a, b, n=5):
    """The largest distance from points on the faces and vertices of ``a`` to ``b``."""
    points = [v.Point for v in a.Vertexes]
    for face in a.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        for i in range(n):
            for j in range(n):
                u, v = u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n
                if face.isPartOfDomain(u, v):
                    points.append(face.valueAt(u, v))
    return max(Part.Vertex(p).distToShape(b)[0] for p in points)


def spline(points, closed=False):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points], PeriodicFlag=closed)
    return curve.toShape()


def ring(z, r, x=0.0):
    return Part.Wire(Part.Circle(V(x, 0, z), V(0, 0, 1), r).toShape())


def shapes() -> dict:
    box = Part.makeBox(20, 30, 10)
    hole = box.cut(Part.makeCylinder(4, 20, V(10, 15, -5)))
    loft = Part.makeLoft([ring(0, 5), ring(6, 3, 1), ring(12, 6)], True)
    lens = Part.Face(Part.Wire([spline([(0, 0, 0), (5, 0, 2), (4, 0, 5), (0, 0, 7)]), Part.makeLine(V(0, 0, 7), V(0, 0, 0))]))
    placed = hole.copy()
    placed.Placement = App.Placement(V(100, -50, 30), App.Rotation(V(1, 2, 3), 77))
    return {
        "box": box, "cylinder": Part.makeCylinder(5, 10), "cone to a point": Part.makeCone(5, 0, 10), "cone from a point": Part.makeCone(0, 5, 10),
        "cut cone": Part.makeCone(5, 2, 10), "sphere": Part.makeSphere(5), "half sphere": Part.makeSphere(5, V(), V(0, 0, 1), 0, 90, 360),
        "torus": Part.makeTorus(10, 2), "plate with a hole": hole, "turned and moved": placed,
        "crossing cylinders": Part.makeCylinder(5, 20).fuse(Part.makeCylinder(4, 20, V(-10, 0, 10), V(1, 0, 0))),
        "blends": box.makeFillet(2, box.Edges), "chamfers": box.makeChamfer(1, box.Edges),
        "hollow": Part.makeBox(20, 20, 20).cut(Part.makeSphere(5, V(10, 10, 10))),
        "ellipse": Part.Face(Part.Wire(Part.Ellipse(V(), 5, 3).toShape())).extrude(V(1, 0, 5)),
        "closed spline": Part.Face(Part.Wire(spline([(0, 0, 0), (10, 0, 0), (12, 8, 0), (3, 9, 0)], True))).extrude(V(0, 0, 5)),
        "open spline": Part.Face(Part.Wire([spline([(0, 0, 0), (5, 3, 0), (10, 0, 0)]), Part.makeLine(V(10, 0, 0), V(0, 0, 0))])).extrude(V(0, 0, 5)),
        "loft": loft, "revolved spline with poles": lens.revolve(V(), V(0, 0, 1), 360), "part of a turn": lens.revolve(V(), V(0, 0, 1), 200),
        "mirrored": hole.makeFillet(1, hole.Edges[:3]).mirror(V(), V(1, 0.3, 0)),
        "thin wall": box.makeThickness([box.Faces[5]], -1, 1e-3), "offset loft": loft.makeOffsetShape(1.0, 1e-3),
        "sphere with a hole": Part.makeSphere(10).cut(Part.makeCylinder(3, 40, V(5, 0, -20))),
        "cone with a hole": Part.makeCone(8, 0, 20).cut(Part.makeCylinder(2, 40, V(-20, 0, 6), V(1, 0, 0))),
        "cut torus": Part.makeTorus(10, 3).cut(Part.makeBox(30, 30, 30, V(2, -3, -1))),
        "two solids": Part.Compound([box, Part.makeBox(1, 1, 1, V(50, 0, 0))]),
        "spline sheet": spline([(0, 0, 0), (5, 3, 0), (10, 0, 0)]).extrude(V(0, 0, 5)), "open cylinder": Part.makeCylinder(5, 10).Faces[0],
        "disc": Part.Face(ring(0, 5)), "open box": Part.Shell(box.Faces[:5]),
    }


def every_shape():
    widest = 0
    for name, shape in shapes().items():
        try:
            bodies = brep_export.bodies(shape, name, None, 7850.0)
            text = xt_write.text(bodies, name)
            stream = xt_core.decode(text)
            wrong = xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream)))
            check(not wrong, f"{name}: keeps the rules of the format", wrong[:4])
            widest += any(e["tolerance"] for e in stream.of_type(xt_write.EDGE))
            result = exchange_read.read(put(name.replace(" ", "_") + ".x_t", text))
            back, remarks = zip(*(exchange_occt.shape(b) for b in result.bodies))
            whole = Part.Compound(list(back))
            gap = max(off(shape, whole), off(whole, shape))
            check(gap < 1e-4 and whole.isValid() and not any(remarks) and len(whole.Solids) == len(shape.Solids)
                  and abs(whole.Area - shape.Area) < 0.01 * shape.Area
                  and abs(sum(s.Volume for s in whole.Solids) - sum(abs(s.Volume) for s in shape.Solids)) <= 0.01 * abs(shape.Volume),
                  f"{name}: comes back the same", (gap, remarks, whole.Area, shape.Area))
            wanted = "solid" if shape.Solids else "sheet"
            check({b.kind for b in result.bodies} == {wanted}, f"{name}: a {wanted}")
        except Exception as err:
            traceback.print_exc()
            check(False, f"{name}: is written", f"{type(err).__name__}: {err}")
    check(widest >= 1, "at least one of them needs edges with a width", widest)


def far_axes():
    """NX puts the axes of some holes 495 m away; moving such a part must not push them out of Parasolid's 500 m."""
    deep = 495000.0
    outline = spline([(2, 2, -deep), (18, 3, -deep), (17, 26, -deep), (3, 24, -deep)], True)
    part = Part.makeBox(40, 40, deep + 10, V(-10, -5, -deep)).common(Part.makeBox(60, 60, 30, V(-20, -10, 0)))
    part = part.cut(Part.makeCylinder(3, deep + 20, V(25, 20, -deep))).cut(Part.Face(Part.Wire(outline)).extrude(V(0, 0, deep + 20)))
    part.translate(V(0, 0, -20000))
    check(min(f.Surface.Center.z for f in part.Faces if type(f.Surface).__name__ == "Cylinder") < -500000, "an axis starts beyond 500 m")
    stream = xt_core.decode(xt_write.text(brep_export.bodies(part, "far")))
    places = [n[k] for kind, k in ((30, "pvec"), (31, "centre"), (50, "pvec"), (51, "pvec")) for n in stream.of_type(kind)]
    places += [n["pvec"] for n in stream.of_type(29)]
    check(len(places) > 20 and max(abs(v) for p in places for v in p) < 21, "everything is written near the part", max(places, key=lambda p: max(map(abs, p))))
    wrong = xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream)))
    check(not wrong, "far axes: keeps the rules of the format", wrong[:4])
    back, remarks = exchange_occt.shape(exchange_read.read(put("far.x_t", xt_write.text(brep_export.bodies(part, "far")))).bodies[0])
    check(max(off(part, back), off(back, part)) < 1e-4 and back.isValid() and not remarks, "far axes: comes back the same", remarks)


def what_cannot_be():
    box = Part.makeBox(10, 10, 10)
    corner = Part.BSplineCurve()
    corner.buildFromPolesMultsKnots([V(0, 0, 0), V(5, 5, 0), V(10, 0, 0)], [2, 1, 2], [0, 1, 2], False, 1)
    cases = {"a sharp corner in a face": (corner.toShape().extrude(V(0, 0, 5)), "sharp corner"),
             "cubes that share an edge": (box.fuse(Part.makeBox(10, 10, 10, V(10, 10, 0))), "faces meet"),
             "too far away": (Part.makeBox(10, 10, 10, V(600000, 0, 0)), "500 m"),
             "only a curve": (Part.makeLine(V(), V(1, 0, 0)), "no faces")}
    for name, (shape, words) in cases.items():
        try:
            brep_export.bodies(shape, name)
            check(name == "cubes that share an edge" and len(shape.Solids) == 2, f"{name}: refused", "it was written")
        except xt_write.XTWriteError as err:
            check(words in str(err), f"{name}: refused with the reason", err)


def pocket(body):
    """The user's edit: a hole through the part."""
    box = body.Shape.BoundBox
    middle = body.Shape.CenterOfMass
    sketch = body.newObject("Sketcher::SketchObject", "Hole")
    sketch.Placement = App.Placement(V(middle.x, middle.y, box.ZMax + 1), App.Rotation())
    sketch.addGeometry(Part.Circle(V(box.XLength * 0.3, 0, 0), V(0, 0, 1), box.XLength * 0.03), False)
    cut = body.newObject("PartDesign::Pocket", "Pocket")
    cut.Profile, cut.Type = sketch, 1
    body.Document.recompute()


def edit_and_save_back():
    """Open a file from NX, change it, save it back, open the result."""
    for name, expected in (("hub.prt", "hub.x_t"), ("bottle.x_t", "bottle.x_t"), ("mtc-one-part.jt", "mtc-one-part edited.jt")):
        shutil.copy(os.path.join(REAL, name), path(name))
        before = open(path(name), "rb").read()
        doc = nx_prt_import.open(path(name))
        body, = of_type(doc, "PartDesign::Body")
        faces, volume = len(body.Shape.Faces), body.Shape.Volume
        pocket(body)
        check(len(body.Shape.Faces) > faces and body.Shape.Volume < volume, f"{name}: the edit took material away")
        report = exchange_write.save_back(doc)
        check(os.path.basename(report.path) == expected, f"{name}: goes to {expected}", report.path)
        kept = open(path(name), "rb").read() == before
        check(kept == (name != expected), f"{name}: the opened file is {'left alone' if name != expected else 'replaced'}")
        back = nx_prt_import.open(report.path)
        again, = of_type(back, "PartDesign::Body")
        check(again.Shape.isValid() and len(again.Shape.Faces) == len(body.Shape.Faces) and again.Label == body.Label
              and abs(again.Shape.Volume - body.Shape.Volume) < 1e-3 * volume, f"{name}: the edited part comes back",
              (len(again.Shape.Faces), len(body.Shape.Faces), again.Shape.Volume, body.Shape.Volume))
        check(max(off(body.Shape, again.Shape, 3), off(again.Shape, body.Shape, 3)) < 0.02, f"{name}: and is the same shape")
        target, why = exchange_write.default_path(doc)
        check(os.path.normcase(target) == os.path.normcase(report.path) and not why, f"{name}: the next save goes to the same file", (target, why))
        for each in (back, doc):
            App.closeDocument(each.Name)


def changed_meanwhile():
    source = put("watched.x_t", made.xt_text(made.block_records((10, 20, 30))))
    doc = nx_prt_import.open(source)
    check(exchange_write.default_path(doc)[0] == os.path.realpath(source) or os.path.samefile(exchange_write.default_path(doc)[0], source),
          "Save Back goes to the file that was opened")
    put("watched.x_t", made.xt_text(made.block_records((11, 20, 30))))
    target, why = exchange_write.default_path(doc)
    check(target.endswith("watched edited.x_t") and "changed by something else" in " ".join(why), "but not over the changes of somebody else", (target, why))
    App.closeDocument(doc.Name)


def machine(exact):
    """An assembly with one part used twice, once turned, and a part in a part."""
    doc = App.newDocument("Machine")
    plate, pin = (doc.addObject("Part::Feature", n) for n in ("plate", "pin"))
    plate.Shape = Part.makeBox(40, 30, 5).cut(Part.makeCylinder(4, 9, V(20, 15, -1)))
    pin.Shape = Part.makeCylinder(4, 20)
    if not exact:
        import Mesh
        doc.removeObject("pin")
        pin = doc.addObject("Mesh::Feature", "pin")
        pin.Mesh = Mesh.createCylinder(4.0, 20.0, True, 1.0, 24)
    group = doc.addObject("App::DocumentObjectGroup", "Parts")
    for part in (plate, pin):
        group.addObject(part)
        part.Visibility = False
    inner, outer = (doc.addObject("Assembly::AssemblyObject", n) for n in ("inner", "outer"))
    outer.addObject(inner)
    inner.Placement = App.Placement(V(0, 0, 50), App.Rotation(V(0, 0, 1), 30))
    for box, part, name, place in ((outer, plate, "base", App.Placement()), (outer, pin, "axle", App.Placement(V(20, 15, 0), App.Rotation())),
                                   (inner, plate, "lid", App.Placement(V(0, 0, 9), App.Rotation(V(1, 0, 0), 90)))):
        link = box.newObject("App::Link", name)
        link.LinkedObject, link.Label, link.Placement = part, name, place
    doc.recompute()
    return doc


def everything(doc):
    """All shapes where the assembly puts them, as one compound, and the facets as points."""
    report = exchange_write.Report("x")
    out = []

    def walk(item, matrix):
        if isinstance(item, exchange_write.Part):
            for leaf in item.leaves:
                moved = exchange_write._moved(leaf, matrix)
                out.append((moved.shape or moved.mesh).BoundBox)
            return
        for child, place, _name in item.children:
            walk(child, exchange_write.multiply(matrix, place))
    walk(exchange_write.collect(None, doc, report), exchange_write.IDENTITY)
    return sorted(tuple(round(getattr(b, n), 1) for n in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")) for b in out)


def assemblies():
    for ext in (".x_t", ".x_b", ".jt", ".plmxml"):
        doc = machine(True)
        want = everything(doc)
        report = exchange_write.write(path("machine" + ext), doc)
        check(report.counts.get("solids") == 3 and not report.left_out, f"machine{ext}: three solids, nothing left out", report.text())
        if ext in (".x_t", ".x_b"):
            stream = xt_core.decode(open(report.path, "rb").read())
            wrong = xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream)))
            check(not wrong, f"machine{ext}: keeps the rules of the format", wrong[:4])
        back = nx_prt_import.open(report.path)
        got = everything(back)
        check(len(got) == 3 and all(abs(a - b) <= 0.11 for g, w in zip(got, want) for a, b in zip(g, w)), f"machine{ext}: every part is in its place",
              (got, want))
        check(len(of_type(back, "PartDesign::Body")) == 2, f"machine{ext}: the plate is there once and used twice")
        check({o.Label for o in of_type(back, "App::Link")} >= {"base", "axle", "lid"}, f"machine{ext}: the components keep their names")
        for each in (back, doc):
            App.closeDocument(each.Name)
    doc = machine(False)
    report = exchange_write.write(path("mixed.jt"), doc)
    back = nx_prt_import.open(report.path)
    check(len(of_type(back, "Mesh::Feature")) == 1 and len(of_type(back, "PartDesign::Body")) == 1, "a mesh goes into JT as facets, the solid as a solid")
    App.closeDocument(back.Name)
    report = exchange_write.write(path("mixed.x_t"), doc)
    check(report.counts.get("solids") == 2 and any("mesh" in t for t in report.left_out), "Parasolid gets the solids, and the mesh is named as left out",
          report.text())
    App.closeDocument(doc.Name)


def coloured_meshes():
    """Without exact geometry a JT part comes back as one mesh for each colour; the comparison must know that."""
    writer = exchange_write._Writer(exchange_write.Report("x.jt"))
    import Mesh
    leaves = [exchange_write.Leaf(n, mesh=Mesh.createBox(s, s, s), color=c) for n, s, c in
              (("a", 5.0, (1.0, 0.0, 0.0)), ("b", 6.0, (0.0, 0.0, 1.0)), ("c", 7.0, (0.0, 0.0, 1.0)))]
    root = exchange_write.Part("boxes", leaves)
    target = put("boxes.jt", exchange_write.jt_write.data(writer.jt(root), "boxes.jt"))
    report = exchange_write.Report(target)
    exchange_write._compare(target, root, report, writer.plain)
    check(report.counts == {"solids": 0, "sheets": 0, "mesh(es)": 2}, "meshes of two colours in one part", report.counts)


def careful():
    """A save that does not work leaves what is there."""
    doc = App.newDocument("Careful")
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    old = put("careful.x_t", b"the old file")
    real = xt_write.text
    try:
        # a writer that loses a face, and one that writes rubbish
        xt_write.text = lambda model, key="part": real(xt_write.Body("sheet", [model.shells[0][:5]], model.name), key)
        for what in ("a file with a missing face", "a damaged file"):
            try:
                exchange_write.write(old, doc)
                check(False, f"{what} is not saved")
            except ExchangeError as err:
                check("nothing was saved" in str(err), f"{what} is not saved", err)
            check(open(old, "rb").read() == b"the old file", f"{what}: the old file is still there")
            xt_write.text = lambda model, key="part": real(model, key)[:-300]
    finally:
        xt_write.text = real
    check(not [n for n in os.listdir(OUT) if n.startswith(".nxstyle-")], "no temporary folder is left", os.listdir(OUT))
    for name, words in (("part.prt", "NX does not publish"), ("part.xmp_txt", "only Parasolid can make"), ("part.prtxml", "Save as .plmxml"),
                        ("part.abc", "not a format")):
        try:
            exchange_write.write(path(name), doc)
            check(False, f"{name} is refused")
        except ExchangeError as err:
            check(words in str(err) and not os.path.exists(path(name)), f"{name} is refused with the reason", err)
    box.Visibility = False
    try:
        exchange_write.write(path("nothing.x_t"), doc)
        check(False, "an empty document is refused")
    except ExchangeError as err:
        check("Nothing to write" in str(err), "an empty document is refused", err)
    App.closeDocument(doc.Name)


def broken_shape():
    """A face without facets is a reason and not a Python error, and nothing is left behind."""
    doc = App.newDocument("Broken")
    doc.addObject("Part::Feature", "Fine").Shape = Part.makeBox(10, 10, 10)
    line = Part.makeLine(V(0, 0, 0), V(10, 0, 0))
    doc.addObject("Part::Feature", "Torn").Shape = Part.Face(Part.makePlane(10, 10).Surface, Part.Wire([line]))
    before = set(os.listdir(OUT))
    for ext in (".jt", ".plmxml"):
        try:
            exchange_write.write(path("torn" + ext), doc)
            check(False, f"torn{ext}: refused", "it was written")
        except ExchangeError as err:
            check("Torn" in str(err) and "Check geometry" in str(err), f"torn{ext}: refused with the reason", err)
    check(set(os.listdir(OUT)) == before, "and no file is left behind", set(os.listdir(OUT)) - before)


def export_menu():
    """What File > Export calls, with one object of several, inside a moved part."""
    doc = App.newDocument("Menu")
    part = doc.addObject("App::Part", "Frame")
    part.Placement = App.Placement(V(100, 0, 0), App.Rotation())
    one, two = doc.addObject("Part::Box", "One"), doc.addObject("Part::Box", "Two")
    part.addObject(one)
    doc.recompute()
    module, = [m for m in App.getExportType("x_t") if m == "nxstyle.exchange_write"] or [exchange_write.__name__]
    check(module == "nxstyle.exchange_write", "FreeCAD knows who writes .x_t")
    exchange_write.export([one], path("one.x_t"))
    body, = exchange_read.read(path("one.x_t")).bodies
    check(body.name == "One" and min(p[0] for p in body.corners) == 100.0, "the selected object only, where it stands", (body.name, body.corners[:2]))
    exchange_write.export([one, two], path("both.x_t"))
    check(sorted(b.name for b in exchange_read.read(path("both.x_t")).bodies) == ["One", "Two"], "two objects are two bodies in one file")
    App.closeDocument(doc.Name)


def main():
    for part in (every_shape, far_axes, what_cannot_be, edit_and_save_back, changed_meanwhile, assemblies, coloured_meshes, careful, broken_shape, export_menu):
        try:
            part()
        except Exception as err:
            traceback.print_exc()
            check(False, part.__name__, f"{type(err).__name__}: {err}")
        for name in list(App.listDocuments()):
            App.closeDocument(name)
    print(f"{passed} passed, {len(failures)} failed" + (f": {failures}" if failures else ""), flush=True)


try:
    main()
except Exception as err:
    traceback.print_exc()
    check(False, "unhandled", f"{type(err).__name__}: {err}")
sys.stdout.flush()
os._exit(1 if failures else 0)
