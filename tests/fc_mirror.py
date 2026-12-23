# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mirror Body about a plane picked on a moved Body (run with freecadcmd; not part of the unit tests):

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

from nxstyle import pattern_ui  # noqa: E402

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


def main():
    for test in (test_face_of_the_body, test_face_of_its_feature, test_datum_plane, test_feature_as_the_source):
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
