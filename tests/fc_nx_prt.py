# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX, Parasolid, JT and PLM XML files in a real FreeCAD kernel, and the NX Tube:

    NXSTYLE_OUT=folder freecadcmd tests/fc_nx_prt.py

Files made from the published formats have a known size; the numbers for the real files
in tests/data/nx come from NX itself or from a second file of the same part (see the
README there).
"""

import math
import os
import sys
import tempfile
import traceback
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
sys.path.insert(0, HERE)

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

import exchange_bytes as made  # noqa: E402
from nxstyle import design_shape, exchange_occt, exchange_read, nx_prt_import  # noqa: E402
from nxstyle.exchange_model import ExchangeError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
REAL = os.path.join(HERE, "data", "nx")
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def near(got, want, what, slack=1e-6):
    check(abs(got - want) <= slack * max(1.0, abs(want)), what, f"{got:.6f} for {want:.6f}")


def write(name, data):
    path = os.path.join(OUT, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def of_type(doc, kind):
    return [o for o in doc.Objects if o.TypeId == kind]


def box(shape):
    b = shape.BoundBox
    return [round(v, 4) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


def blocks():
    """The same block of 10 x 20 x 30 at 1, 2, 3 in every exact form."""
    records = made.block_records((10, 20, 30), at=(1, 2, 3))
    files = {"block.x_t": made.xt_text(records), "block.xmt_bin": made.xt_binary(records, True),
             "block.prt": made.nx_part(made.xt_binary(records, True, "partition"))}
    for version in ("8.0", "9.5", "10.5"):
        files[f"block{version[:-2]}.jt"] = made.jt_block(version, (10.0, 20.0, 30.0), made.xt_binary(records), at=(1.0, 2.0, 3.0))
    for name, data in files.items():
        doc = nx_prt_import.open(write(name, data))
        body, = of_type(doc, "PartDesign::Body")
        shape = body.Shape
        check(body.BaseFeature is not None and len(shape.Solids) == 1 and shape.isValid() and shape.Shells[0].isClosed(),
              f"{name}: one editable Body with a valid, closed solid")
        near(shape.Volume, 6000.0, f"{name}: volume")
        near(shape.Area, 2200.0, f"{name}: area")
        check(box(shape) == [1, 2, 3, 11, 22, 33], f"{name}: position", box(shape))
        check((len(shape.Faces), len(shape.Edges), len(shape.Vertexes)) == (6, 12, 8), f"{name}: 6 faces, 12 edges, 8 corners")
        check(body.NXSourceFile == name, f"{name}: the Body names its file")
        App.closeDocument(doc.Name)


def colours():
    shades = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 0.0), (0.0, 1.0, 1.0), (1.0, 0.0, 1.0)]
    normals = [(-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1)]
    for name, data in (("colour.x_t", made.xt_text(made.block_records((10, 20, 30), colors=shades))),
                       ("colour.x_b", made.xt_binary(made.block_records((10, 20, 30), colors=shades), True))):
        body, = exchange_read.read(write(name, data)).bodies
        shape, _remarks = exchange_occt.shape(body)
        for order, faces in (("file", shape.Faces), ("another", shape.Faces[::-1]), ("mixed", shape.Faces[2:] + shape.Faces[:2])):
            other = Part.Compound(faces)
            got, unknown = exchange_occt.face_colors(body, other)
            wanted = [shades[normals.index(tuple(round(v) for v in f.normalAt(0, 0)))] for f in other.Faces]
            check(got == wanted and not unknown, f"{name}: each side has its colour, faces in {order} order", got if got != wanted else "")


def facets_only():
    doc = nx_prt_import.open(write("facets.jt", made.jt_block("10.5", (1.0, 2.0, 3.0), unit="Inches")))
    mesh, = of_type(doc, "Mesh::Feature")
    near(mesh.Mesh.Volume, 6 * 25.4 ** 3, "facets in inches: volume", 1e-5)
    check(mesh.Mesh.isSolid() and "(facets)" in mesh.Label, "facets are closed, and their label says what they are", mesh.Label)
    check(not of_type(doc, "PartDesign::Body"), "facets are not passed off as a Body")
    App.closeDocument(doc.Name)


def assembly():
    doc = nx_prt_import.open(write("machine.jt", made.jt_assembly("9.5")))
    links = {o.Label: o for o in of_type(doc, "App::Link")}
    check(sorted(links) == ["pin", "plate", "plate 2"], "assembly: its components", sorted(links))
    check(len(of_type(doc, "Assembly::AssemblyObject")) == 1 and len(of_type(doc, "Mesh::Feature")) == 2,
          "assembly: each different part is there once")
    base = links["plate 2"].Placement.Base
    check((base - App.Vector(101.6, 127, 152.4)).Length < 1e-3, "assembly: a position given in inches", tuple(base))
    turned = links["plate 2"].Placement.Rotation.multVec(App.Vector(1, 0, 0))
    check((turned - App.Vector(0, 1, 0)).Length < 1e-6, "assembly: a quarter turn", tuple(turned))
    pin = links["pin"].LinkedObject.Mesh.BoundBox
    check(abs(pin.ZLength - 30.0) < 1e-4, "assembly: the metric part in the inch assembly has its size", pin.ZLength)
    doc.saveAs(os.path.join(OUT, "machine.FCStd"))
    name = doc.Name
    App.closeDocument(name)
    doc = App.openDocument(os.path.join(OUT, "machine.FCStd"))
    check(len(of_type(doc, "App::Link")) == 3, "assembly: it is the same after saving and opening")
    App.closeDocument(doc.Name)


def real_files():
    doc = nx_prt_import.open(os.path.join(REAL, "hub.prt"))
    shape = of_type(doc, "PartDesign::Body")[0].Shape
    check(shape.isValid() and len(shape.Faces) == 23 and shape.isClosed(), "Unigraphics part: valid, 23 faces")
    near(shape.Volume, 38799753.3479, "Unigraphics part: volume of its Parasolid twin", 1e-9)
    App.closeDocument(doc.Name)
    partition = zlib.decompress(open(os.path.join(REAL, "mtc-polycarb.partition.z"), "rb").read())
    doc = nx_prt_import.open(write("polycarb.prt", made.nx_part(partition)))
    ours = of_type(doc, "PartDesign::Body")[0].Shape
    check(ours.isValid() and len(ours.Faces) == 35, "NX part: valid, 35 faces")
    App.closeDocument(doc.Name)
    report = nx_prt_import.import_into_document(App.newDocument("one"), os.path.join(REAL, "mtc-one-part.jt"))
    theirs = of_type(App.ActiveDocument, "PartDesign::Body")[0].Shape
    near(ours.Volume, theirs.Volume, "NX part: the volume of NX's own JT export of it", 1e-9)
    near(ours.Area, theirs.Area, "NX part: the area of NX's own JT export of it", 1e-9)
    check(not report.complete and "INCOMPLETE" in report.text(), "a file with missing parts is called incomplete")
    check("(incomplete)" in report.root.Label, "and so is the assembly in the tree", report.root.Label)
    App.closeDocument(App.ActiveDocument.Name)


def refusals():
    before = set(App.listDocuments())
    for name, data, word in (("creo.prt", b"#UGC:2 PART 1\n", "Creo"), ("cut.prt", open(os.path.join(REAL, "hub.prt"), "rb").read()[:20000], "cut off"),
                             ("empty.jt", b"", "empty")):
        try:
            nx_prt_import.open(write(name, data))
            check(False, f"{name} is refused")
        except ExchangeError as err:
            check(word in str(err), f"{name} is refused in plain words", err)
    check(set(App.listDocuments()) == before, "a refused file leaves no document behind")
    doc = App.newDocument("kept")
    doc.UndoMode = 1
    doc.addObject("App::FeaturePython", "Mine")
    try:
        nx_prt_import.insert(os.path.join(OUT, "cut.prt"), doc.Name)
    except ExchangeError:
        pass
    check([o.Name for o in doc.Objects] == ["Mine"], "a refused import leaves the document as it was")
    App.closeDocument(doc.Name)
    # a corner moved away from its faces: the kernel's result must not pass without a word
    records = [(k, n, {**v, "pvec": (0.005, 0.005, 0.005)} if k == 29 and v["pvec"] == (0.0, 0.0, 0.0) else v)
               for k, n, v in made.block_records((10, 20, 30))]
    try:
        body, = exchange_read.read(write("bent.x_b", made.xt_binary(records))).bodies
        _shape, remarks = exchange_occt.shape(body)
        check(bool(remarks), "a corner away from its faces is reported", remarks)
    except ExchangeError as err:
        check(True, "a corner away from its faces is refused", err)


def tubes():
    line_edge = Part.LineSegment(App.Vector(0, 0, 0), App.Vector(0, 0, 50)).toShape()
    rod = design_shape.tube([line_edge], 10.0, 0.0)
    check(rod.isValid(), "Tube: valid rod")
    near(rod.Volume, math.pi * 25.0 * 50.0, "Tube: solid rod", 1e-4)
    pipe = design_shape.tube([line_edge], 10.0, 6.0)
    check(pipe.isValid(), "Tube: valid pipe")
    near(pipe.Volume, math.pi * (25.0 - 9.0) * 50.0, "Tube: hollow pipe", 1e-4)


def main():
    for part in (blocks, colours, facets_only, assembly, real_files, refusals, tubes):
        try:
            part()
        except Exception:
            check(False, part.__name__, traceback.format_exc())
    print(f"{len(failures)} failed" if failures else "all passed", flush=True)


try:
    main()
except Exception:
    check(False, "unhandled", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
