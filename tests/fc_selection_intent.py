# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection Intent host semantics (run with freecadcmd; not unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_selection_intent.py

Tranche 4 of the NX parity programme. Builds a boss + pocket + blend part in
PartDesign (block 60x40x10, cylindrical boss r8 z10..18 with a filleted top edge,
rectangular pocket x38..54 y14..26 z5..10, a filleted vertical corner, and the
three edges at the (60,0,10) corner filleted into a spherical corner patch) and asserts the face-rule
sets exactly. The expected faces are identified from the constructed geometry
(surface type and centre of mass), independently of the rule code. Also pins snap
points (end/mid/centre/intersection/quadrant/existing/inferred) on host geometry.
Prints one line per check, writes them to results.txt, exits non-zero on failure.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import selection_core as core  # noqa: E402
from nxstyle import selection_intent as intent  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(a, b, tol=1e-6):
    return abs(a - b) < tol


def xy_plane(body):
    return next(f for f in body.Origin.OriginFeatures
                if getattr(f, "Role", "") == "XY_Plane")


def rect_sketch(body, name, x0, y0, x1, y1, offset=0.0):
    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(xy_plane(body), "")]
    sk.MapMode = "FlatFace"
    if offset:
        sk.AttachmentOffset = App.Placement(App.Vector(0, 0, offset), App.Rotation())
    pts = [App.Vector(x0, y0, 0), App.Vector(x1, y0, 0),
           App.Vector(x1, y1, 0), App.Vector(x0, y1, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
    return sk


def build_part():
    doc = App.newDocument("SelectionIntentCheck")
    doc.UndoMode = 1
    body = doc.addObject("PartDesign::Body", "Body")
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = rect_sketch(body, "BaseSketch", 0, 0, 60, 40)
    pad.Length = 10
    boss_sketch = body.newObject("Sketcher::SketchObject", "BossSketch")
    boss_sketch.AttachmentSupport = [(xy_plane(body), "")]
    boss_sketch.MapMode = "FlatFace"
    boss_sketch.AttachmentOffset = App.Placement(App.Vector(0, 0, 10), App.Rotation())
    boss_sketch.addGeometry(Part.Circle(App.Vector(15, 20, 0), App.Vector(0, 0, 1), 8), False)
    boss = body.newObject("PartDesign::Pad", "Boss")
    boss.Profile = boss_sketch
    boss.Length = 8
    pocket = body.newObject("PartDesign::Pocket", "Pocket")
    pocket.Profile = rect_sketch(body, "PocketSketch", 38, 14, 54, 26, offset=10)
    pocket.Length = 5
    doc.recompute()
    shape = pocket.Shape
    edges = []
    for i, edge in enumerate(shape.Edges, 1):
        bb = edge.BoundBox
        boss_top = (edge.Curve.TypeId == "Part::GeomCircle" and close(bb.ZMin, 18)
                    and close(bb.ZMax, 18))
        corner = (close(bb.YMin, 0) and close(bb.YMax, 0) and close(edge.Length, 10)
                  and (close(bb.XMin, 0) and close(bb.XMax, 0)
                       or close(bb.XMin, 60) and close(bb.XMax, 60)))
        top_front = (close(bb.YMin, 0) and close(bb.YMax, 0) and close(bb.ZMin, 10)
                     and close(bb.ZMax, 10) and edge.Length > 50)
        top_right = (close(bb.XMin, 60) and close(bb.XMax, 60) and close(bb.ZMin, 10)
                     and close(bb.ZMax, 10) and edge.Length > 30)
        if boss_top or corner or top_front or top_right:
            edges.append(f"Edge{i}")
    check(len(edges) == 5, "fixture fillet edges found (boss top, two corners, two top edges)",
          edges)
    fillet = body.newObject("PartDesign::Fillet", "Blend")
    fillet.Base = (pocket, edges)
    fillet.Radius = 2
    doc.recompute()
    check(fillet.isValid() and not fillet.Shape.isNull() and len(fillet.Shape.Solids) == 1,
          "fixture boss+pocket+blend part builds as one solid",
          f"valid={fillet.isValid()} volume={fillet.Shape.Volume:.2f}")
    return doc, body, fillet


def face_named(shape, surface, com, tol=0.6):
    """The FaceN whose surface type and centre of mass match the construction."""
    for i, face in enumerate(shape.Faces, 1):
        c = face.CenterOfMass
        if face.Surface.TypeId == surface and abs(c.x - com[0]) < tol \
                and abs(c.y - com[1]) < tol and abs(c.z - com[2]) < tol:
            return f"Face{i}"
    return None


def main():
    print("FreeCAD version:", App.Version(), flush=True)
    doc, _body, fillet = build_part()
    shape = fillet.Shape
    faces, adjacency = intent.face_records(shape)
    check(len(faces) == len(shape.Faces), "face records cover every face",
          f"{len(faces)} records, {len(shape.Faces)} faces")

    boss_side = face_named(shape, "Part::GeomCylinder", (15, 20, 13))
    boss_top = face_named(shape, "Part::GeomPlane", (15, 20, 18))
    boss_fillet = face_named(shape, "Part::GeomToroid", (15, 20, 17.2))
    pocket_bottom = face_named(shape, "Part::GeomPlane", (46, 20, 5))
    pocket_walls = {face_named(shape, "Part::GeomPlane", com) for com in
                    ((46, 14, 7.5), (46, 26, 7.5), (38, 20, 7.5), (54, 20, 7.5))}
    top = face_named(shape, "Part::GeomPlane", (30, 20, 10), tol=3.0)
    def narrow_cylinder(f):
        return f["surface"] == "cylinder" and f["span_deg"] is not None \
            and abs(f["span_deg"] - 90) < 1.0

    corner_blend = next((name for name, f in faces.items()
                         if narrow_cylinder(f)
                         and abs(f["point"][0] - 0.7) < 0.6
                         and abs(f["point"][1] - 0.7) < 0.6), None)
    sphere = next((name for name, f in faces.items() if f["surface"] == "sphere"), None)
    top_blends = {name for name, f in faces.items()
                  if narrow_cylinder(f) and f["point"][2] > 9}
    corner60_blend = next((name for name, f in faces.items()
                           if narrow_cylinder(f) and f["point"][0] > 59
                           and f["point"][1] < 2 and f["point"][2] < 9), None)
    named = [boss_side, boss_top, boss_fillet, pocket_bottom, top, corner_blend, sphere,
             corner60_blend]
    check(all(named) and None not in pocket_walls and len(top_blends) == 2,
          "ground-truth faces identified from the construction",
          f"boss={boss_side},{boss_top},{boss_fillet} pocket={pocket_bottom},"
          f"{sorted(pocket_walls)} corner={corner_blend} sphere={sphere} "
          f"top blends={sorted(top_blends)}")

    boss_set = {boss_side, boss_top, boss_fillet}
    pocket_set = pocket_walls | {pocket_bottom}
    for seed in (boss_side, boss_top, boss_fillet):
        found, note = intent.face_elements(shape, seed, "boss")
        check(set(found) == boss_set and note == "",
              f"Boss Faces from {seed} is exactly side+top+fillet", f"{sorted(found)} {note}")
    for seed in (pocket_bottom, sorted(pocket_walls)[0]):
        found, note = intent.face_elements(shape, seed, "pocket")
        check(set(found) == pocket_set and note == "",
              f"Pocket Faces from {seed} is exactly bottom+four walls",
              f"{sorted(found)} {note}")

    found, note = intent.face_elements(shape, boss_fillet, "tangent")
    check(set(found) == boss_set and note == "",
          "Tangent Faces from the boss fillet is side+fillet+top", sorted(found))
    left = face_named(shape, "Part::GeomPlane", (0, 21, 5))
    front = face_named(shape, "Part::GeomPlane", (30, 0, 4))
    right = face_named(shape, "Part::GeomPlane", (60, 21, 4))
    # Tangent-connected shell of the block: corner blend -> front/left planes -> top
    # blends -> top/right planes -> corner patch. Back, bottom, boss and pocket meet
    # it sharply and stay out.
    tangent_shell = {corner_blend, left, front, right, top, sphere, corner60_blend} \
        | top_blends
    found, note = intent.face_elements(shape, corner_blend, "tangent")
    check(set(found) == tangent_shell and note == "",
          "Tangent Faces from the corner blend is the tangent-connected shell",
          sorted(found))

    found, note = intent.face_elements(shape, boss_fillet, "blend")
    check(set(found) == {boss_fillet} and note == "",
          "Blend Faces from the boss fillet is the fillet alone", sorted(found))
    seed = sorted(top_blends)[0]
    found, note = intent.face_elements(shape, seed, "blend")
    check(set(found) == top_blends | {sphere, corner60_blend} and note == "",
          "Blend Faces rounds the corner through the spherical patch",
          f"{sorted(found)} {note}")

    for seed, rule, word in ((sorted(pocket_walls)[0], "boss", "no clean boss"),
                             (boss_side, "pocket", "no clean pocket"),
                             (boss_side, "blend", "not a blend face"),
                             (top, "boss", "no clean boss")):
        found, note = intent.face_elements(shape, seed, rule)
        check(set(found) == {seed} and word in note,
              f"{core.FACE_RULE_LABELS[rule]} from {seed} refuses with the reason", note)
    found, note = intent.face_elements(shape, boss_side, "rib")
    check(set(found) == {boss_side} and "not offered" in note,
          "Rib Faces is named not offered on the host too", note)
    found, note = intent.face_elements(shape, boss_side, "single")
    check(found == [boss_side] and note == "", "Single Face is the seed alone", found)

    # ------------------------------------------------------------ snap points
    line = Part.makeLine(App.Vector(0, 0, 0), App.Vector(10, 0, 0))
    circle = Part.makeCircle(5, App.Vector(20, 0, 0), App.Vector(0, 0, 1))
    arc = Part.makeCircle(5, App.Vector(0, 0, 0), App.Vector(0, 0, 1), 0, 90)
    cross_a = Part.makeLine(App.Vector(0, 10, 0), App.Vector(10, 0, 0))
    cross_b = Part.makeLine(App.Vector(0, 0, 0), App.Vector(10, 10, 0))
    crossing = Part.makeCompound([cross_a, cross_b])

    def snap(kind, shape_, picked, context=None):
        return intent.snap_point(kind, shape_, App.Vector(*picked), context)

    def is_point(point, expected, tol=1e-6):
        return all(abs(a - b) < tol for a, b in
                   zip((point.x, point.y, point.z), expected))

    check(is_point(snap("midpoint", line, (1, 0, 0)), (5, 0, 0)),
          "Mid Point of a line is its midpoint")
    mid_arc = snap("midpoint", arc, (5, 0, 0))
    check(is_point(mid_arc, (5 / math.sqrt(2), 5 / math.sqrt(2), 0), 1e-5),
          "Mid Point of a quarter arc is at 45 degrees", mid_arc)
    check(is_point(snap("endpoint", line, (9, 0, 0)), (10, 0, 0)),
          "End Point is the nearer end")
    check(is_point(snap("center", circle, (25, 0, 0)), (20, 0, 0)),
          "Center of a circle is its centre")
    check(is_point(snap("quadrant", circle, (20, 4, 0)), (20, 5, 0)),
          "Quadrant Point is the nearest quadrant")
    check(is_point(snap("quadrant", arc, (-5, 0, 0)), (0, 5, 0)),
          "Quadrant Point stays on the arc actually present")
    check(is_point(snap("intersection", cross_a, (4, 6, 0), crossing), (5, 5, 0), 1e-5),
          "Intersection Point is where the curves cross")
    check(is_point(snap("quadrant", circle, (14, 0, 0)), (15, 0, 0))
          and is_point(snap("quadrant", circle, (20, -6, 0)), (20, -5, 0)),
          "Quadrant Point finds the -X and -Y quadrants")
    check(is_point(snap("inferred", circle, (25, 0, 0)), (20, 0, 0)),
          "Inferred Point on a circle's rim is its centre")
    holed = Part.makePlane(100, 100).cut(Part.makeCylinder(4, 10, App.Vector(20, 20, -5)))
    face = holed.Faces[0]
    check(is_point(snap("inferred", face, (80, 70, 0)), (80, 70, 0)),
          "Inferred Point far from a hole keeps the clicked spot")
    at45 = 4.4 / math.sqrt(2)
    check(is_point(snap("inferred", face, (20 + at45, 20 + at45, 0)), (20, 20, 0)),
          "Inferred Point beside a hole takes its centre")
    vertex = line.Vertexes[0]
    check(is_point(snap("existing", vertex, (3, 3, 3)), (0, 0, 0)),
          "Existing Point is the vertex itself")
    check(is_point(snap("inferred", line, (4.8, 0, 0)), (5, 0, 0)),
          "Inferred Point near the middle takes the midpoint")
    check(is_point(snap("inferred", line, (0.2, 0, 0)), (0, 0, 0)),
          "Inferred Point near the end takes the endpoint")
    far = Part.makeLine(App.Vector(0, 20, 0), App.Vector(10, 20, 0))
    for kind, shape_, word in (("existing", line, "pick a vertex"),
                               ("intersection", far, "meets no other edge")):
        try:
            snap(kind, shape_, (0, 0, 0), crossing if kind == "intersection" else None)
            check(False, f"{kind} refusal names the reason", "no error raised")
        except intent.SnapError as e:
            check(word in str(e), f"{kind} refusal names the reason", str(e))

    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    import traceback

    traceback.print_exc()
    check(False, "fc_selection_intent completed without exception")
print(f"{'FAIL' if failures else 'PASS'} fc_selection_intent: {len(failures)} failure(s)")
os._exit(1 if failures else 0)
