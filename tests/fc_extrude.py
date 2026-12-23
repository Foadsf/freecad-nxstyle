# SPDX-License-Identifier: LGPL-2.1-or-later
"""Extrude's limits and direction on real PartDesign features (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_extrude.py

The command's own adapter and Boolean swap build the features; what is checked is the solid. Prints one line
per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import command_core as core  # noqa: E402
from nxstyle import controller  # noqa: E402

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


def square(doc, body, z, at=(10, 10), side=10):
    """A square sketch at height z, in body."""
    sketch = body.newObject("Sketcher::SketchObject", "Sketch")
    sketch.Placement.Base = App.Vector(0, 0, z)
    x, y = at
    corners = [App.Vector(x, y, 0), App.Vector(x + side, y, 0), App.Vector(x + side, y + side, 0),
               App.Vector(x, y + side, 0)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))
    doc.recompute()
    return sketch


def block(doc, name="Body", size=(30, 30, 40)):
    """A Body holding a block from z = 0."""
    body = doc.addObject("PartDesign::Body", name)
    stock = doc.addObject("Part::Box", name + "Stock")
    stock.Length, stock.Width, stock.Height = size
    body.BaseFeature = stock
    doc.recompute()
    return body


def z_range(before, after):
    """The heights between which material was added or removed."""
    changed = after.cut(before) if after.Volume > before.Volume else before.cut(after)
    box = changed.BoundBox
    return round(box.ZMin, 6), round(box.ZMax, 6)


def session(doc, body, sketch, limits=None, carried=None):
    return SimpleNamespace(doc=doc, sketch=sketch, sketch_body=body, edges=None, carried=carried or {},
                           body_type="solid", extrude_set=limits is not None,
                           extrude_limits=limits or (0.0, 10.0), draft_set=False, draft=(0.0, 0.0))


def build(s, type_id, body="sketch", target="sketch"):
    plan = {"feature": type_id, "body": body, "target": target, "binder": body != "sketch", "common": False,
            "body_type": "solid"}
    feature, _result = controller.ExtrudeAdapter().build(s, plan)
    s.doc.recompute()
    return feature


def test_two_sided_survives_a_rebuild():
    """Changing the Boolean or the target rebuilds the feature from what carry() read."""
    doc = App.newDocument("Rebuild")
    body = block(doc)
    sketch = square(doc, body, 20)
    before = body.Tip.Shape
    pocket = build(session(doc, body, sketch, limits=(-5.0, 10.0)), "PartDesign::Pocket")
    first = z_range(before, pocket.Shape)
    check(pocket.SideType == "Two sides", "Start -5, End 10 builds two sided", pocket.SideType)
    carried = controller.ExtrudeAdapter().carry(pocket)
    body.removeObject(pocket)
    doc.removeObject(pocket.Name)
    body.Tip = body.Group[0] if body.Group[0].TypeId != "Sketcher::SketchObject" else body.BaseFeature
    doc.recompute()
    again = build(session(doc, body, sketch, carried=carried), "PartDesign::Pocket")
    check(again.SideType == "Two sides", "a rebuilt feature is still two sided", again.SideType)
    check(z_range(before, again.Shape) == first, "and cuts the same heights", (z_range(before, again.Shape), first))


def test_two_sided_survives_the_boolean_swap():
    doc = App.newDocument("Swap")
    body = block(doc)
    sketch = square(doc, body, 40)                                 # on the top face
    pad = build(session(doc, body, sketch, limits=(-5.0, 10.0)), "PartDesign::Pad")
    check(pad.SideType == "Two sides" and pad.Length2.Value == 5, "the Pad is two sided",
          (pad.SideType, pad.Length2.Value))
    s = session(doc, body, sketch)
    s.feature = lambda: doc.getObject(s.feature_name)
    s.feature_name = pad.Name
    plan = core.swap_plan("PartDesign::Pad", "subtract")
    try:
        controller.Controller._do_swap(SimpleNamespace(session=s, log=print), "subtract", plan)
    except AttributeError:
        pass                                                       # freecadcmd has no edit mode to reopen
    pocket = doc.getObject(s.feature_name)
    check(pocket.TypeId == "PartDesign::Pocket", "the swap made a Pocket", pocket.TypeId)
    check(pocket.SideType == "Two sides" and pocket.Length2.Value == 5, "the swapped Pocket is still two sided",
          (pocket.SideType, pocket.Length.Value, pocket.Length2.Value))


def test_binder_profile_direction():
    """Subtract or Unite into a Body other than the sketch's: the profile is a binder."""
    for type_id, z, want in (("PartDesign::Pocket", 30, (20, 30)), ("PartDesign::Pad", 40, (40, 50))):
        doc = App.newDocument("Binder")
        target = block(doc, "Target")
        own = doc.addObject("PartDesign::Body", "SketchBody")
        sketch = square(doc, own, z)
        before = target.Tip.Shape
        name = type_id.split("::")[-1]
        # the same request in the sketch's own Body says which way the feature goes
        same = block(doc, "Same")
        direct = build(session(doc, same, square(doc, same, z), limits=(0.0, 10.0)), type_id)
        s = session(doc, own, sketch, limits=(0.0, 10.0))
        feature = build_into(s, type_id, target)
        got = z_range(before, feature.Shape) if abs(feature.Shape.Volume - before.Volume) > 1e-6 else None
        ref = z_range(before, direct.Shape)
        check(ref == want, f"a {name} 0..10 in the sketch's Body changes {want}", ref)
        check(got == want, f"a {name} 0..10 into another Body goes the same way", got)


def test_binder_direction_survives_the_boolean_swap():
    doc = App.newDocument("BinderSwap")
    target = block(doc, "Target")
    own = doc.addObject("PartDesign::Body", "SketchBody")
    sketch = square(doc, own, 40)                                  # on the target's top face
    before = target.Tip.Shape
    pad = build_into(session(doc, own, sketch, limits=(0.0, 10.0)), "PartDesign::Pad", target)
    s = session(doc, own, sketch)
    s.feature = lambda: doc.getObject(s.feature_name)
    s.feature_name = pad.Name
    try:
        controller.Controller._do_swap(SimpleNamespace(session=s, log=print), "subtract",
                                       core.swap_plan("PartDesign::Pad", "subtract"))
    except AttributeError:
        pass
    pocket = doc.getObject(s.feature_name)
    got = z_range(before, pocket.Shape) if abs(pocket.Shape.Volume - before.Volume) > 1e-6 else None
    check(got == (30, 40), "a Pad in another Body swapped to Subtract cuts into the body", got)


def build_into(s, type_id, target):
    plan = {"feature": type_id, "body": "target", "target": target.Name, "binder": True, "common": False,
            "body_type": "solid"}
    feature, _result = controller.ExtrudeAdapter().build(s, plan)
    s.doc.recompute()
    return feature


def main():
    for test in (test_two_sided_survives_a_rebuild, test_two_sided_survives_the_boolean_swap,
                 test_binder_profile_direction, test_binder_direction_survives_the_boolean_swap):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_extrude.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
