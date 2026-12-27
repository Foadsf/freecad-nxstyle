# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fit, Center and Exploded View from picks, in a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_assembly_picks.py

The commands themselves run; their dialogs and the selection are stood in for. Prints one line per check,
writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
from PySide import QtWidgets  # noqa: E402

from nxstyle import assembly_host as host  # noqa: E402
from nxstyle import assembly_ui as ui  # noqa: E402
from nxstyle import commands  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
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


def assembly(*parts):
    """An assembly of links to (name, shape, position) parts."""
    doc = App.newDocument("Picks")
    doc.UndoMode = 1
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    out = []
    for name, shape, at in parts:
        source = doc.addObject("Part::Feature", name + "Src")
        source.Shape = shape
        link = doc.addObject("App::Link", name)
        link.LinkedObject = source
        link.Placement.Base = App.Vector(*at)
        asm.addObject(link)
        out.append(link)
    doc.recompute()
    return (doc, asm, *out)


def face(obj, test):
    """The element name of obj's first face that passes test(face)."""
    return next("Face%d" % (i + 1) for i, f in enumerate(obj.Shape.Faces) if test(f))


def planar(axis, at):
    """A planar face normal to axis (0, 1 or 2) lying at that coordinate."""
    def test(f):
        box = f.BoundBox
        lo, hi = ((box.XMin, box.XMax), (box.YMin, box.YMax), (box.ZMin, box.ZMax))[axis]
        return abs(lo - at) < 1e-6 and abs(hi - at) < 1e-6
    return test


def cylinder(f):
    return isinstance(f.Surface, Part.Cylinder)


def joints(asm):
    group = host.joint_group(asm)
    return [o for o in group.Group if "JointType" in o.PropertiesList]


def run(command, doc, asm, picks, seat=False, dialog_kind="ConstraintDialog"):
    """Activate command with picks [(component, sub)]; returns what it told the user."""
    said = []

    def accept(dialog):
        if seat:
            dialog.seat.setChecked(True)
        return QtWidgets.QDialog.Accepted

    with mock.patch.object(ui, "_assembly_or_warn", lambda: (doc, asm)), \
            mock.patch.object(ui, "_picks", lambda _a: [(c, s, c.Label) for c, s in picks]), \
            mock.patch.object(ui, "exec_dialog", accept), \
            mock.patch.object(commands, "show_information", lambda text: said.append(text)):
        command().Activated()
    return " ".join(said)


def plate_and_pin():
    plate = Part.makeBox(40, 40, 5).cut(Part.makeCylinder(3, 5, App.Vector(20, 20, 0)))
    pin = Part.makeCylinder(3, 12)
    doc, asm, p, q = assembly(("Plate", plate, (0, 0, 0)), ("Pin", pin, (60, 0, 20)))
    host.fix_component(doc, asm, p)
    return doc, asm, p, q, face(p, cylinder), face(q, cylinder)


def test_fit_does_not_guess_the_seats():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    said = run(ui.FitCommand, doc, asm, [(plate, hole), (pin, shank)], seat=True)
    check(not joints(asm), "two ends to choose from: Fit makes nothing", [j.Label for j in joints(asm)])
    check("seat" in said, "and asks for the seat faces", said)


def test_fit_seats_the_picked_faces():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    top, end = face(plate, planar(2, 5)), face(pin, planar(2, 20))
    run(ui.FitCommand, doc, asm, [(plate, hole), (pin, shank), (plate, top), (pin, end)], seat=True)
    box = pin.Shape.BoundBox
    check(len(joints(asm)) == 2, "Fit with picked seats makes both joints", len(joints(asm)))
    check(abs(box.Center.x - 20) < 1e-4 and abs(box.Center.y - 20) < 1e-4, "the pin is in the hole", box)
    check(abs(box.ZMin - 5) < 1e-4 or abs(box.ZMax - 5) < 1e-4, "an end of the pin on the picked top", box)


def test_fit_refuses_a_side_face_as_seat():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    side, end = face(plate, planar(0, 0)), face(pin, planar(2, 20))
    run(ui.FitCommand, doc, asm, [(plate, hole), (pin, shank), (plate, side), (pin, end)], seat=True)
    check(not joints(asm), "a face along the axis is not a seat", [j.Label for j in joints(asm)])


def walls_and_part(x):
    """Walls whose inner faces are x = 0 and x = 100, and a 20 mm part between them."""
    doc, asm, left, right, part = assembly(("Left", Part.makeBox(10, 30, 30), (-10, 0, 0)),
                                           ("Right", Part.makeBox(10, 30, 30), (100, 0, 0)),
                                           ("Part", Part.makeBox(20, 10, 10), (x, 0, 0)))
    host.fix_component(doc, asm, left)
    host.fix_component(doc, asm, right)
    walls = [(left, face(left, planar(0, 0))), (right, face(right, planar(0, 100)))]
    return doc, asm, part, walls


def test_center_from_either_side_of_the_part():
    for name, at in (("near", lambda x: x), ("far", lambda x: x + 20)):
        for x in (15.0, 70.0):
            doc, asm, part, walls = walls_and_part(x)
            run(ui.CenterCommand, doc, asm, [(part, face(part, planar(0, at(x))))] + walls)
            box = part.Shape.BoundBox
            check(abs(box.XMin - 40) < 1e-4 and abs(box.XMax - 60) < 1e-4,
                  f"Center by the {name} face, part at {x:g}: 40 to 60", (box.XMin, box.XMax))


def test_center_refuses_a_face_across_the_walls():
    doc, asm, part, walls = walls_and_part(15.0)
    said = run(ui.CenterCommand, doc, asm, [(part, face(part, planar(1, 0)))] + walls)
    check(not [j for j in joints(asm)], "a face across the walls makes no Center", said)


def test_exploded_view_leaves_the_assembly_centre():
    doc, asm, a, _b, c = assembly(("A", Part.makeBox(10, 10, 10), (0, 0, 0)),
                                  ("B", Part.makeBox(10, 10, 10), (100, 0, 0)),
                                  ("C", Part.makeBox(10, 10, 10), (200, 0, 0)))
    seen = []

    class Dialog:
        def __init__(self, steps, **_kw):
            seen.extend(steps)

    with mock.patch.object(ui, "ExplodedViewDialog", Dialog), \
            mock.patch.object(ui, "_assembly_or_warn", lambda: (doc, asm)), \
            mock.patch.object(ui, "_picks", lambda _a: [(a, "", "A"), (c, "", "C")]), \
            mock.patch.object(ui, "exec_dialog", lambda _d: QtWidgets.QDialog.Rejected):
        ui.ExplodedViewCommand().Activated()
    steps = dict(seen)
    check(steps["A"][0] < -19 and steps["C"][0] > 19, "the end parts move outwards", steps)


def main():
    for test in (test_fit_does_not_guess_the_seats, test_fit_seats_the_picked_faces,
                 test_fit_refuses_a_side_face_as_seat, test_center_from_either_side_of_the_part,
                 test_center_refuses_a_face_across_the_walls, test_exploded_view_leaves_the_assembly_centre):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_assembly_picks.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
