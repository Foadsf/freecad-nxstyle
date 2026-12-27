# SPDX-License-Identifier: LGPL-2.1-or-later
"""The assembly constraints and Exploded View on picked geometry, in a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_assembly_picks.py

What the dialogs do with the picks; the dialogs themselves are in fc_assembly_panels.py. Prints one line per check,
writes them to results.txt, exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import assembly_host as host  # noqa: E402
from nxstyle import assembly_tools as tools  # noqa: E402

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


def fit(doc, asm, a, b, seats=()):
    """Fit as the dialog does it; what it told the user."""
    seat1, seat2, problem = host.seat_faces(*a, *b, seats)
    if problem:
        return problem
    return " ".join(host.apply_fit(doc, asm, *a, *b, seat1, seat2)[1])


def plate_and_pin():
    plate = Part.makeBox(40, 40, 5).cut(Part.makeCylinder(3, 5, App.Vector(20, 20, 0)))
    pin = Part.makeCylinder(3, 12)
    doc, asm, p, q = assembly(("Plate", plate, (0, 0, 0)), ("Pin", pin, (60, 0, 20)))
    host.fix_component(doc, asm, p)
    return doc, asm, p, q, face(p, cylinder), face(q, cylinder)


def test_fit_does_not_guess_the_seats():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    said = fit(doc, asm, (plate, hole), (pin, shank))
    check(not joints(asm), "two ends to choose from: Fit makes nothing", [j.Label for j in joints(asm)])
    check("seat" in said, "and asks for the seat faces", said)


def test_fit_seats_the_picked_faces():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    top, end = face(plate, planar(2, 5)), face(pin, planar(2, 20))
    fit(doc, asm, (plate, hole), (pin, shank), [(plate, top), (pin, end)])
    box = pin.Shape.BoundBox
    check(len(joints(asm)) == 2, "Fit with picked seats makes both joints", len(joints(asm)))
    check(abs(box.Center.x - 20) < 1e-4 and abs(box.Center.y - 20) < 1e-4, "the pin is in the hole", box)
    check(abs(box.ZMin - 5) < 1e-4 or abs(box.ZMax - 5) < 1e-4, "an end of the pin on the picked top", box)


def test_fit_refuses_a_side_face_as_seat():
    doc, asm, plate, pin, hole, shank = plate_and_pin()
    side, end = face(plate, planar(0, 0)), face(pin, planar(2, 20))
    fit(doc, asm, (plate, hole), (pin, shank), [(plate, side), (pin, end)])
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
            host.apply_center(doc, asm, part, face(part, planar(0, at(x))), *walls[0], *walls[1])
            box = part.Shape.BoundBox
            check(abs(box.XMin - 40) < 1e-4 and abs(box.XMax - 60) < 1e-4,
                  f"Center by the {name} face, part at {x:g}: 40 to 60", (box.XMin, box.XMax))


def test_center_refuses_a_face_across_the_walls():
    doc, asm, part, walls = walls_and_part(15.0)
    _joint, said = host.apply_center(doc, asm, part, face(part, planar(1, 0)), *walls[0], *walls[1])
    check(not [j for j in joints(asm)], "a face across the walls makes no Center", said)


def plate_and_block():
    """A fixed plate and a tilted block, with the plate's top and the block's nearly downward face."""
    turn = App.Rotation(App.Vector(1, 2, 0), 20)
    doc, asm, plate, block = assembly(("Plate", Part.makeBox(40, 40, 5), (0, 0, 0)), ("Block", Part.makeBox(10, 12, 14), (60, 5, 20)))
    block.Placement.Rotation = turn
    doc.recompute()
    host.fix_component(doc, asm, plate)
    down = min((f"Face{i}" for i in range(1, 7)), key=lambda s: host.face_descriptor(block, s)["normal"][2])
    return doc, asm, plate, block, face(plate, planar(2, 5)), down


def look(comp, sub):
    f = host.face_descriptor(comp, sub)
    return round(f["normal"][2], 6), round(f["center"][2], 6)


def test_touch_and_align_turn_the_free_part():
    for way, normal in (("touch", -1), ("align", 1), (None, -1)):
        for free_first in (False, True):
            doc, asm, plate, block, top, down = plate_and_block()
            pair = (block, down, plate, top) if free_first else (plate, top, block, down)
            joint, said = host.apply_touch_align(doc, asm, *pair, way=way)
            check(joint is not None and look(block, down) == (normal, 5) and plate.Placement.isIdentity(1e-9),
                  f"{way or 'nearest'}, the {'free' if free_first else 'fixed'} part first", (look(block, down), said))
    doc, asm, plate, block, top, down = plate_and_block()
    host.apply_touch_align(doc, asm, plate, top, block, down, "touch", 7)
    check(look(block, down) == (-1, 12), "Distance 7, facing each other", look(block, down))


def test_relations():
    for kind, angle, want in (("Parallel", None, (0, 180)), ("Perpendicular", None, (90,)), ("Angle", 30.0, (30, 150))):
        for free_first in (False, True):
            doc, asm, plate, block, top, down = plate_and_block()
            pair = (block, down, plate, top) if free_first else (plate, top, block, down)
            joint, said = host.apply_relation(doc, asm, kind, *pair, angle=angle)
            got = math.degrees(math.acos(max(-1.0, min(1.0, look(block, down)[0]))))
            check(joint is not None and min(abs(got - w) for w in want) < 1e-3 and plate.Placement.isIdentity(1e-9)
                  and abs(host.joint_residual(doc, asm, joint)[0]) < 1e-3, f"{kind}, free first {free_first}", (got, said))


def test_concentric():
    doc, asm, plate, pin, _hole, _shank = plate_and_pin()

    def rim(comp, z):
        return next(f"Edge{i}" for i, e in enumerate(comp.Shape.Edges, 1)
                    if isinstance(e.Curve, Part.Circle) and abs(e.Curve.Center.z - z) < 1e-6)
    joint, said = host.apply_relation(doc, asm, "Concentric", pin, rim(pin, 20), plate, rim(plate, 5))
    box = pin.Shape.BoundBox
    check(joint is not None and abs(box.Center.x - 20) < 1e-4 and abs(box.Center.y - 20) < 1e-4
          and min(abs(box.ZMin - 5), abs(box.ZMax - 5)) < 1e-4, "Concentric puts the rims together", (box, said))


def test_bond_keeps_both_where_they_stand():
    doc, asm, plate, block, _top, _down = plate_and_block()
    at = App.Placement(block.Placement)
    joint, said = host.bond(doc, asm, block, plate)
    asm.solve()
    doc.recompute()
    check(joint is not None and block.Placement.isSame(at, 1e-6), "Bond moves nothing", (block.Placement, said))
    motion = tools.motion(doc, asm)
    check(motion is None or motion["total"] == 0, "and leaves no freedom", motion and motion["total"])


def test_inside_a_dialogs_undo_step():
    doc, asm, plate, block, top, down = plate_and_block()
    doc.clearUndos()
    at, count = App.Placement(block.Placement), len(doc.Objects)
    doc.openTransaction("Dialog")
    with host.within():
        joint, _said = host.apply_touch_align(doc, asm, plate, top, block, down)
        bad, why = host.apply_relation(doc, asm, "Parallel", plate, "Face1", block, "Face99")
    check(joint is not None and bad is None and len(doc.Objects) == count + 1, "a step that fails takes only its own back", why)
    doc.commitTransaction()
    check(doc.UndoNames == ["Dialog"], "one undo step", doc.UndoNames)
    doc.undo()
    check(len(doc.Objects) == count and block.Placement.isSame(at, 1e-9), "which takes everything back", block.Placement)


def test_exploded_view_leaves_the_assembly_centre():
    doc, asm, a, _b, c = assembly(("A", Part.makeBox(10, 10, 10), (0, 0, 0)),
                                  ("B", Part.makeBox(10, 10, 10), (100, 0, 0)),
                                  ("C", Part.makeBox(10, 10, 10), (200, 0, 0)))
    steps = {c.Label: move for c, move in tools.explosion(asm, [a, c], 20.0)}
    check(steps["A"][0] < -19 and steps["C"][0] > 19, "the end parts move outwards", steps)


def main():
    for test in (test_touch_and_align_turn_the_free_part, test_relations, test_concentric,
                 test_bond_keeps_both_where_they_stand, test_inside_a_dialogs_undo_step, test_fit_does_not_guess_the_seats, test_fit_seats_the_picked_faces,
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
