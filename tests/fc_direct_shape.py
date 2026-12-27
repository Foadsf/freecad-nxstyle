# SPDX-License-Identifier: LGPL-2.1-or-later
"""Synchronous Modeling's geometry against closed-form volumes (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_direct_shape.py

Drafted neighbours, corners between two moved faces, holes ending on slanted faces, holes whose wall is split into
halves, chains of blends, and the refusals. Writes results.txt, exits non-zero when a check fails."""

import math
import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import direct_shape as ds  # noqa: E402

V = App.Vector
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
RESULTS = os.path.join(OUT, "results.txt")
open(RESULTS, "w").close()
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def volume(what, make, expected, faces=None, tol=1e-3):
    try:
        s = make()
    except Exception as e:
        check(False, what, f"{type(e).__name__}: {e}")
        return None
    ok = s.isValid() and len(s.Solids) == 1 and abs(s.Volume - expected) < tol and (faces is None or len(s.Faces) == faces)
    check(ok, what, f"volume {s.Volume:.4f}, expected {expected:.4f}; {len(s.Faces)} faces"
                    + (f", expected {faces}" if faces else ""))
    return s


def refused(what, make, words):
    try:
        s = make()
    except ValueError as e:
        check(words in str(e), what, str(e))
    except Exception as e:
        check(False, what, f"{type(e).__name__}: {e}")
    else:
        check(False, what, f"accepted, volume {s.Volume:.3f}")


def at(shape, axis, value):
    return next(f for f in shape.Faces if ds.kind(f) == "Plane"
                and abs(getattr(f.CenterOfMass, axis) - value) < 1e-6)


def cylinders(shape, radius=None):
    return [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
            and (radius is None or abs(f.Surface.Radius - radius) < 1e-6)]


def frustum(a, b, h, loft=False):
    """A square frustum: a x a at z=0, b x b at z=h; as a loft its flat walls are spline surfaces."""
    def ring(w, z):
        return [V(-w / 2, -w / 2, z), V(w / 2, -w / 2, z), V(w / 2, w / 2, z), V(-w / 2, w / 2, z)]
    low, high = ring(a, 0), ring(b, h)
    if loft:
        return Part.makeLoft([Part.makePolygon([*r, r[0]]) for r in (low, high)], True, True)
    walls = [[low[i], low[(i + 1) % 4], high[(i + 1) % 4], high[i]] for i in range(4)]
    shell = Part.Shell([Part.Face(Part.makePolygon([*c, c[0]])) for c in (low, high, *walls)])
    shell.sewShape()
    solid = Part.Solid(shell)
    if solid.Volume < 0:
        solid.reverse()
    return solid


def frustum_volume(a, b, h):
    return h * (a * a + a * b + b * b) / 3


def main():
    box = Part.makeBox(40, 30, 20)
    top, side, front = at(box, "z", 20), at(box, "x", 40), at(box, "y", 0)

    volume("Pull Face out", lambda: ds.pull(box, [top], 5), 40 * 30 * 25, 6)
    volume("Pull Face in", lambda: ds.pull(box, [top], -5), 40 * 30 * 15, 6)
    volume("Pull Face, two faces that meet: the corner is filled", lambda: ds.pull(box, [top, side], 5), 45 * 30 * 25, 6)
    volume("Pull Face along a vector at 45 degrees", lambda: ds.pull(box, [top], 5 * math.sqrt(2), V(1, 0, 1)),
           24000 + 40 * 30 * 5, 8)
    refused("Pull Face right through the part", lambda: ds.pull(box, [top], -20), "nothing of the part")

    cone = frustum(40, 20, 20)                               # walls lean in by 0.5 per unit of height
    ftop = at(cone, "z", 20)
    volume("Pull Face beside drafted walls goes straight up", lambda: ds.pull(cone, [ftop], 4),
           frustum_volume(40, 20, 20) + 20 * 20 * 4, 10)
    volume("Offset Region out follows drafted walls", lambda: ds.offset_region(cone, [ftop], 4),
           frustum_volume(40, 16, 24), 6)
    volume("Offset Region in follows drafted walls", lambda: ds.offset_region(cone, [ftop], -4),
           frustum_volume(40, 24, 16), 6)
    refused("Offset Region farther in than the walls reach", lambda: ds.offset_region(cone, [ftop], -25), "reach")
    lofted = frustum(40, 20, 20, loft=True)
    check(type(lofted.Faces[0].Surface).__name__ != "Plane", "a loft's flat walls are spline surfaces")
    volume("Offset Region follows drafted walls stored as splines, without a seam", lambda: ds.offset_region(
        lofted, [at(lofted, "z", 20)], 4), frustum_volume(40, 16, 24), 6)
    volume("Offset Region of all six faces", lambda: ds.offset_region(box, box.Faces, 2), 44 * 34 * 24, 6)

    drilled = box.cut(Part.makeCylinder(4, 20, V(12, 15, 0))).fuse(Part.makeCylinder(5, 10, V(28, 15, 20)))
    dtop = at(drilled, "z", 20) if any(abs(f.CenterOfMass.z - 20) < 1e-6 and f.Area > 500 for f in drilled.Faces) else None
    base_v = 24000 - math.pi * 16 * 20 + math.pi * 25 * 10
    volume("Offset Region out: the hole stays open, the boss stays put", lambda: ds.offset_region(drilled, [dtop], 3),
           base_v + (1200 - math.pi * 16 - math.pi * 25) * 3, 9)
    volume("Offset Region in: the boss keeps standing", lambda: ds.offset_region(drilled, [dtop], -3),
           base_v - (1200 - math.pi * 16 - math.pi * 25) * 3, 9)
    volume("Offset Region of a hole's wall makes it smaller", lambda: ds.offset_region(drilled, cylinders(drilled, 4), 1),
           base_v + math.pi * (16 - 9) * 20, 9)

    slope = V(0.2, 0, 1)
    volume("Replace Face by a slanted plane above", lambda: ds.replace_face(box, [top], (V(0, 0, 30), slope)),
           30 * (40 * 30 - 0.2 * 40 * 40 / 2), 6)
    volume("Replace Face by a plane that crosses the face", lambda: ds.replace_face(box, [top], (V(20, 0, 20), slope)),
           24000, 6)
    volume("Replace Face with an offset", lambda: ds.replace_face(box, [top], (V(0, 0, 30), V(0, 0, 1)), 2), 1200 * 32, 6)
    volume("Replace Face on drafted walls by a slanted plane keeps six faces",
           lambda: ds.replace_face(cone, [ftop], (V(0, 0, 22), V(0.1, 0, 1))),
           _slanted_frustum(22, 0.1), 6)
    refused("Replace Face by a plane square to the face", lambda: ds.replace_face(box, [top], (V(0, 0, 0), V(1, 0, 0))),
            "square")
    stair = _stair()
    volume("Make Coplanar, step to step",
           lambda: ds.make_coplanar(stair, at(stair, "z", 10), at(stair, "z", 20)), 40 * 30 * 20, 6)

    plate = Part.makeBox(40, 30, 20).cut(Part.makeCylinder(4, 20, V(12, 15, 0)))
    volume("Resize a hole up", lambda: ds.resize_cylinder(plate, cylinders(plate)[0], 12), 24000 - math.pi * 36 * 20, 7)
    volume("Resize a hole down", lambda: ds.resize_cylinder(plate, cylinders(plate)[0], 4), 24000 - math.pi * 4 * 20, 7)
    boss = box.fuse(Part.makeCylinder(5, 10, V(20, 15, 20)))
    volume("Resize a boss up", lambda: ds.resize_cylinder(boss, cylinders(boss)[0], 14), 24000 + math.pi * 490, 8)
    volume("Resize a boss down", lambda: ds.resize_cylinder(boss, cylinders(boss)[0], 6), 24000 + math.pi * 90, 8)
    blind = box.cut(Part.makeCylinder(4, 12, V(12, 15, 8)))
    volume("Resize a blind hole keeps its depth", lambda: ds.resize_cylinder(blind, cylinders(blind)[0], 6),
           24000 - math.pi * 9 * 12, 8)
    wedge = ds.replace_face(box, [top], (V(20, 0, 20), slope)).cut(Part.makeCylinder(4, 60, V(20, 15, -10)))
    volume("Resize a hole through a slanted face, up", lambda: ds.resize_cylinder(wedge, cylinders(wedge)[0], 16),
           24000 - math.pi * 64 * 20, 7)
    volume("Resize a hole through a slanted face, down", lambda: ds.resize_cylinder(wedge, cylinders(wedge)[0], 4),
           24000 - math.pi * 4 * 20, 7)
    half = Part.Face(Part.Wire([Part.makeCircle(4, V(12, 15, 0), V(0, 0, 1), 0, 180),
                                Part.makeCircle(4, V(12, 15, 0), V(0, 0, 1), 180, 360)])).extrude(V(0, 0, 20))
    split = box.cut(half)
    check(len(cylinders(split)) == 2, "a hole whose wall is two halves", len(cylinders(split)))
    volume("Resize a hole whose wall is two halves", lambda: ds.resize_cylinder(split, cylinders(split)[0], 12),
           24000 - math.pi * 36 * 20)

    volume("Move Face: a hole sideways", lambda: ds.move_faces(plate, [cylinders(plate)[0]], App.Placement(V(10, 3, 0), App.Rotation())),
           24000 - math.pi * 16 * 20, 7)
    moved = ds.move_faces(plate, [cylinders(plate)[0]], App.Placement(V(10, 3, 0), App.Rotation()))
    c = cylinders(moved)[0].Surface.Center
    check(abs(c.x - 22) < 1e-6 and abs(c.y - 18) < 1e-6, "and it is where it was sent", (round(c.x, 4), round(c.y, 4)))
    volume("Move Face: a hole through a slanted face", lambda: ds.move_faces(
        wedge, [cylinders(wedge)[0]], App.Placement(V(10, 0, 0), App.Rotation())), 24000 - math.pi * 16 * 18, 7)
    volume("Move Face: a planar face along its normal", lambda: ds.move_faces(
        cone, [ftop], App.Placement(V(0, 0, 4), App.Rotation())), frustum_volume(40, 16, 24), 6)
    volume("Move Face: a planar face turned about its middle", lambda: ds.move_faces(
        box, [side], App.Placement(V(0, 0, 0), App.Rotation(V(0, 1, 0), 10), V(40, 15, 10))), 24000, 6)
    pocket = box.cut(Part.makeBox(10, 10, 8, V(5, 10, 12)))
    inner = [f for f in pocket.Faces if 5 - 1e-6 <= f.CenterOfMass.x <= 15 + 1e-6 and f.CenterOfMass.z < 19
             and 10 - 1e-6 <= f.CenterOfMass.y <= 20 + 1e-6 and f.Area < 101]
    volume("Move Face: a pocket", lambda: ds.move_faces(pocket, inner, App.Placement(V(15, 0, 0), App.Rotation())),
           24000 - 800, 11)

    two = box.cut(Part.makeCylinder(3, 20, V(8, 8, 0))).cut(Part.makeCylinder(5, 8, V(28, 15, 12)))
    volume("Make Coaxial: a through hole onto a blind hole's axis", lambda: ds.make_coaxial(
        two, cylinders(two, 3)[0], cylinders(two, 5)[0]), 24000 - math.pi * 25 * 8 - math.pi * 9 * 12, 9)
    cross = box.cut(Part.makeCylinder(3, 20, V(8, 8, 0))).cut(Part.makeCylinder(2, 40, V(0, 22, 10), V(1, 0, 0)))
    refused("Make Coaxial: axes that are not parallel", lambda: ds.make_coaxial(
        cross, cylinders(cross, 3)[0], cylinders(cross, 2)[0]), "not parallel")

    def rounded(r, n):
        edges = [e for e in box.Edges if abs(e.CenterOfMass.z - 10) < 1e-6][:n]
        return box.makeFillet(r, edges)
    corner = 1 - math.pi / 4
    one = rounded(3, 1)
    volume("Resize Blend up", lambda: ds.resize_blend(one, cylinders(one)[0], 6), 24000 - corner * 36 * 20, 7)
    volume("Resize Blend down", lambda: ds.resize_blend(one, cylinders(one)[0], 1), 24000 - corner * 1 * 20, 7)
    refused("Resize Blend: a radius that does not fit", lambda: ds.resize_blend(one, cylinders(one)[0], 60), "")
    rim = Part.makeBox(40, 30, 20)
    rim = rim.makeFillet(5, [e for e in rim.Edges if abs(e.CenterOfMass.z - 10) < 1e-6])
    rim2 = rim.makeFillet(1, [e for e in rim.Edges if abs(e.CenterOfMass.z - 20) < 1e-6])
    want = rim.makeFillet(2, [e for e in rim.Edges if abs(e.CenterOfMass.z - 20) < 1e-6]).Volume
    volume("Resize Blend changes the whole smooth chain", lambda: ds.resize_blend(
        rim2, next(f for f in cylinders(rim2, 1)), 2), want, len(rim2.Faces), tol=1e-2)
    volume("Delete Face: a hole", lambda: ds.delete_faces(plate, cylinders(plate)), 24000, 6)
    volume("Delete Face: a blend", lambda: ds.delete_faces(one, cylinders(one)), 24000, 6)
    refused("Delete Face: one wall of a box", lambda: ds.delete_faces(box, [front]), "close the gap")

    bigger = ds.pull(plate, [at(plate, "x", 40)], 7)
    check(ds.find_again(at(plate, "z", 20), bigger) is not None, "a face that grew is found again")
    check(ds.find_again(cylinders(plate)[0], ds.resize_cylinder(plate, cylinders(plate)[0], 12)) is None,
          "a face that changed is not mistaken for another")


def _stair():
    return Part.makeBox(20, 30, 10).fuse(Part.makeBox(20, 30, 20, V(20, 0, 0))).removeSplitter()


def _slanted_frustum(z0, k):
    """Volume of the 40-to-point square pyramid (walls lean 0.5) below the plane z = z0 - k x, by integration."""
    n, total = 4000, 0.0
    for i in range(n):                                      # slices along x in the scaled coordinate s = x/half-width
        s = -1 + 2 * (i + 0.5) / n
        # on the ray x = s*w(z), w = 20 - z/2; meets the plane where z = z0 - k*s*(20 - z/2)
        z = (z0 - 20 * k * s) / (1 - k * s / 2)
        # integral over z of (half-width)^2 * 2 dz ds  (y from -w to w, x = s w)
        total += 2 * (20 ** 3 - (20 - z / 2) ** 3) * 2 / 3 * (2 / n)
    return total


try:
    main()
except Exception:
    check(False, "uncaught exception", traceback.format_exc())
os._exit(1 if failures else 0)
