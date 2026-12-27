# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mirror Body about a plane picked on a moved Body, and Pattern Feature in two directions (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_mirror.py

Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import pattern_core, pattern_ui  # noqa: E402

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


def moved_body():
    """A 10 mm cube in a Body that stands at x = 100: it fills x 100..110."""
    doc = App.newDocument("Mirror")
    body = doc.addObject("PartDesign::Body", "Body")
    stock = doc.addObject("Part::Box", "Stock")
    body.BaseFeature = stock
    body.Placement.Base = App.Vector(100, 0, 0)
    doc.recompute()
    return doc, body, body.Group[0]


def face_toward_x(obj):
    """The element name of obj's face at its largest x."""
    faces = obj.Shape.Faces
    return "Face%d" % (1 + max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.x))


def mirrored(doc, source, leaf, element):
    pick = SimpleNamespace(leaf=leaf, element=element, label=leaf.Label)
    feature = doc.addObject("Part::Mirroring", "MirrorBody")
    pattern_ui.MirrorPanel.apply_params(None, feature, {"mode": "body"},
                                        {"originals": [SimpleNamespace(leaf=source)], "plane": [pick]})
    doc.recompute()
    box = feature.Shape.BoundBox
    return round(box.XMin, 6), round(box.XMax, 6)


def test_face_of_the_body():
    doc, body, _feature = moved_body()
    got = mirrored(doc, body, body, face_toward_x(body))
    check(got == (110, 120), "mirrored about the face picked through the Body", got)


def test_face_of_its_feature():
    doc, body, feature = moved_body()
    got = mirrored(doc, body, feature, face_toward_x(feature))
    check(got == (110, 120), "mirrored about the face picked on a feature inside the Body", got)


def test_datum_plane():
    doc, body, _feature = moved_body()
    plane = body.newObject("PartDesign::Plane", "Datum")
    plane.Placement = App.Placement(App.Vector(10, 0, 0), App.Rotation(App.Vector(0, 1, 0), 90))
    doc.recompute()
    got = mirrored(doc, body, plane, "")
    check(got == (110, 120), "mirrored about a datum plane of the moved Body", got)


def test_feature_as_the_source():
    """A feature's own shape is in its Body's coordinates; the copy stands in the document's."""
    doc, _body, feature = moved_body()
    got = mirrored(doc, feature, feature, face_toward_x(feature))
    check(got == (110, 120), "a feature of the moved Body, mirrored about its face", got)


def test_body_in_place():
    """Two features mirrored about the top face as one feature of their Body: twice the solid, in one piece."""
    doc = App.newDocument("InPlace")
    body = doc.addObject("PartDesign::Body", "Body")
    block = body.newObject("PartDesign::AdditiveBox", "Block")
    block.Length = block.Width = block.Height = 10
    post = body.newObject("PartDesign::AdditiveBox", "Post")
    post.Length, post.Width, post.Height = 4, 4, 20
    doc.recompute()
    top = "Face%d" % (1 + max(range(len(post.Shape.Faces)), key=lambda i: post.Shape.Faces[i].CenterOfMass.z))
    feature = body.newObject("PartDesign::Mirrored", "MirrorFeature")
    skipped = pattern_core.apply_mirror(feature, {"mode": "united"}, originals=[body], plane_link=(post, [top]))
    body.Tip = feature
    doc.recompute()
    shape = body.Shape
    check(skipped == [] and len(shape.Solids) == 1 and abs(shape.Volume - 2 * 1160) < 1e-6
          and abs(shape.BoundBox.ZMax - 40) < 1e-6, "Mirror Feature, Body in Place: the whole body and its mirror, united",
          (skipped, len(shape.Solids), round(shape.Volume, 3), round(shape.BoundBox.ZMax, 3)))
    check(pattern_core.params_from_mirror_feature(feature)["mode"] == "united", "Edit Parameters reads that mode back")


def test_pattern_in_two_directions():
    """A hole repeated 3 x 4: counted by where the round edges are, in both spacing modes of Direction 2."""
    doc = App.newDocument("Grid")
    body = doc.addObject("PartDesign::Body", "Body")
    plate = body.newObject("PartDesign::AdditiveBox", "Plate")
    plate.Length, plate.Width, plate.Height = 100, 100, 5
    hole = body.newObject("PartDesign::SubtractiveCylinder", "Hole")
    hole.Radius, hole.Height, hole.Placement.Base = 2, 10, App.Vector(10, 90, 0)
    doc.recompute()
    pattern = body.newObject("PartDesign::LinearPattern", "Pattern")

    def holes(**params):
        params = dict({"count": 3, "spacing_mode": "pitch", "pitch": 20}, **params)
        skipped = pattern_core.apply_pattern(pattern, params, originals=[hole],
                                             direction_link=pattern_ui.origin_axis_link(body, "X_Axis"),
                                             direction2_link=pattern_ui.origin_axis_link(body, "Y_Axis"))
        doc.recompute()
        at = {(round(e.Curve.Center.x, 3), round(e.Curve.Center.y, 3)) for e in pattern.Shape.Edges
              if hasattr(e.Curve, "Radius")}
        return skipped, sorted(at)
    want = sorted((x, y) for x in (10, 30, 50) for y in (30, 50, 70, 90))
    for how in ({"spacing_mode2": "pitch", "pitch2": 20}, {"spacing_mode2": "overall", "length2": 60}):
        got = holes(second=True, count2=4, reversed2=True, **how)
        check(got == ([], want), f"Pattern Feature 3 x 4 with Direction 2 reversed ({how['spacing_mode2']})", got)
    back = pattern_core.params_from_feature(pattern)
    check(back["second"] and back["count2"] == 4 and abs(back["pitch2"] - 20) < 1e-9 and back["reversed2"],
          "Edit Parameters reads Direction 2 back", back)
    got = holes(second=False)
    check(got == ([], [(10, 90), (30, 90), (50, 90)]), "without Direction 2 one row is left", got)


def main():
    for test in (test_face_of_the_body, test_face_of_its_feature, test_datum_plane, test_feature_as_the_source,
                 test_body_in_place, test_pattern_in_two_directions):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_mirror.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
