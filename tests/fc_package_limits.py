# SPDX-License-Identifier: LGPL-2.1-or-later
"""What STEP cannot hold is listed and does not stop a release package (freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_package_limits.py

OpenCASCADE writes no semantic AP242 form for an ISO 14405 envelope, a general tolerance, a basic dimension, a
count, a coordinate origin, a surface texture or a note; pmi.json keeps them. The package is made and lists each.
So is the package of an assembly, whose STEP holds the components in place. A frame that names a datum nobody
defined still stops the package. Prints one line per check, writes them to results.txt, exits non-zero when one
fails.
"""
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import ap242, package, package_ui, pmi_ui  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def publish(doc, sub):
    """(losses, None) of the release package, or (None, why it was refused)."""
    doc.recompute()
    doc.saveAs(os.path.join(tempfile.mkdtemp(), f"{sub}.FCStd"))        # the native file is copied from it
    meta = {"part_number": "LIM-1", "revision": "A", "state": "Released", "description": "Limits"}
    try:
        _folder, m, _zip = package_ui.publish(doc, os.path.join(OUT, sub), meta, {"step", "native"}, make_zip=False)
        return m["losses"], None
    except package.PackageError as e:
        return None, str(e)


def plate(doc, name="Plate"):
    box = doc.addObject("Part::Box", name + "Box")
    box.Length, box.Width, box.Height = 40, 30, 10
    hole = doc.addObject("Part::Cylinder", name + "Hole")
    hole.Radius, hole.Height = 5, 10
    hole.Placement.Base = App.Vector(15, 15, 0)
    cut = doc.addObject("Part::Cut", name)
    cut.Base, cut.Tool = box, hole
    doc.recompute()
    return cut


def face(obj, test):
    return next(f"Face{i}" for i, f in enumerate(obj.Shape.Faces, 1) if test(f))


def faces(obj):
    return (face(obj, lambda f: f.Surface.TypeId == "Part::GeomCylinder"),
            face(obj, lambda f: abs(f.BoundBox.ZMin - 10) < 1e-6),
            face(obj, lambda f: abs(f.BoundBox.ZMax) < 1e-6),
            face(obj, lambda f: abs(f.BoundBox.XMax) < 1e-6))


def main():
    check(ap242.available(), "pythonocc is there")
    doc = App.newDocument("Limits")
    part = plate(doc)
    bore, top, bottom, side = faces(part)
    pmi_ui.folder(doc).GeneralTolerance = "ISO 2768-m"
    pmi_ui.create("Dimension", [(part, bore)], doc, DimensionType="Diameter", Fit="H7", Envelope=True, Quantity=2)
    pmi_ui.create("Dimension", [(part, top), (part, bottom)], doc, DimensionType="Distance")
    pmi_ui.create("Dimension", [(part, bore), (part, side)], doc, DimensionType="Coordinate", Axis="X",
                  UpperDeviation=0.1, LowerDeviation=0.1)
    pmi_ui.create("Surface Texture", [(part, top)], doc, Value=0.8)
    pmi_ui.create("Note", [(part, top)], doc, Text=["Deburr"])
    losses, refused = publish(doc, "part")
    check(refused is None, "the part's package is made", refused)
    listed = " | ".join(x["what"] for x in losses or [])
    for what in ("envelope", "general tolerance", "2X", "coordinate", "surface texture", "note"):
        check(what in listed, f"the {what} is listed as not carried by STEP", "" if what in listed else listed)
    check(losses and not any(x["critical"] for x in losses), "none of them is critical")

    pmi_ui.create("Feature Control Frame", [(part, bore)], doc, Characteristic="Position", Tolerance=0.1,
                  DatumReferences=["Z"])
    losses, refused = publish(doc, "undefined-datum")
    check(refused is not None and "datum Z" in refused, "a frame on a datum nobody defined stops the package",
          refused or losses)

    asm_doc = App.newDocument("LimitsAsm")
    asm = asm_doc.addObject("Assembly::AssemblyObject", "Assembly")
    box = asm.newObject("Part::Box", "Own")
    asm_doc.recompute()
    pmi_ui.create("Datum Feature", [(box, "Face6")], asm_doc, Letter="A")
    losses, refused = publish(asm_doc, "assembly")
    check(refused is None and any("components" in x["what"] or "component(s)" in x["what"] for x in losses or []),
          "an assembly's package is made and says what its STEP holds", refused or losses)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
