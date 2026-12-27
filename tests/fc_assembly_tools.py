# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mirror Assembly, Replace Component, Reference Sets, Arrangements and the degrees of freedom on real assemblies.

  $env:NXSTYLE_OUT = "<dir>"; freecadcmd tests/fc_assembly_tools.py     (PASS/FAIL lines in <dir>/results.txt)
"""

import json
import math
import os
import sys
import traceback

import FreeCAD as App
import Part

try:
    REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:
    REPO = os.getcwd()
sys.path.insert(0, os.path.join(REPO, "NXStyle"))

OUT = os.environ.get("NXSTYLE_OUT") or os.path.join(REPO, "build")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "results.txt"), "w", encoding="utf-8")
failures = 0
V = App.Vector


def check(ok, what, detail=""):
    global failures
    if not ok:
        failures += 1
    LOG.write(f"{'PASS' if ok else 'FAIL'} {what}{'' if ok else '  -- ' + str(detail)}\n")
    LOG.flush()


def close(a, b, tol=1e-5):
    return abs(a - b) <= tol * max(1.0, abs(b))


def refused(call):
    try:
        call()
    except (ValueError, KeyError) as e:
        return str(e)
    return ""


def same(a, b):
    """Whether two solids fill the same space."""
    return close(a.common(b).Volume, a.Volume, 1e-4) and close(a.Volume, b.Volume, 1e-4)


def assembly(name):
    doc = App.newDocument(name)
    doc.UndoMode = 1
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    return doc, asm


def part(doc, name, shape):
    o = doc.addObject("Part::Feature", name)
    o.Shape = shape
    return o


def component(doc, asm, name, source, place=None):
    c = asm.newObject("App::Link", name)
    c.LinkedObject = source
    c.Label = name
    if place is not None:
        c.Placement = place
    doc.recompute()
    return c


def face(comp, wanted):
    return next(f"Face{i}" for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1) if wanted(f))


def bore(radius):
    return lambda f: type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6


def mirrors(tools):
    doc, asm = assembly("Mirror")
    plate = part(doc, "PlateSrc", Part.makeBox(40, 20, 5, V(7, 3, 1)).cut(Part.makeCylinder(3, 5, V(17, 13, 1))).cut(
        Part.makeCylinder(3, 5, V(37, 13, 1))))
    hook = part(doc, "HookSrc", Part.makeBox(30, 10, 5).fuse(Part.makeBox(10, 25, 5)).fuse(Part.makeBox(10, 10, 12)))
    at = App.Placement(V(60, 10, 5), App.Rotation(V(1, 2, 3), 35))
    p, h = component(doc, asm, "Plate", plate, at), component(doc, asm, "Hook", hook, at)
    point, normal = V(20, 0, 0), V(1, 0.3, 0).normalize()
    made, notes = tools.mirror(doc, asm, [p], point, normal)
    doc.recompute()
    want = p.Shape.mirror(point, normal)
    check(same(made[0].Shape, want) and made[0] in asm.Group and not notes,
          "a symmetric part is used again exactly where its mirror image is", (made[0].Shape.BoundBox, notes))
    check(made[0].LinkedObject is plate, "it is the same part, not a copy")
    made, notes = tools.mirror(doc, asm, [h], point, normal)
    check(len(notes) == 1 and "not symmetric" in notes[0], "a part of one hand is reported", notes)
    made, notes = tools.mirror(doc, asm, [h], point, normal, "associative")
    doc.recompute()
    check(same(made[0].Shape, h.Shape.mirror(point, normal)) and made[0] in asm.Group,
          "Associative Mirror makes the opposite hand in the assembly", made[0].Shape.BoundBox)
    h.Placement = App.Placement(V(80, 0, 0), App.Rotation())
    doc.recompute()
    check(same(made[0].Shape, h.Shape.mirror(point, normal)), "and it follows the original")
    top = face(p, lambda f: type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.9)
    q, n = tools.plane_in(asm, p, top)
    check(close(n.dot(at.Rotation.multVec(V(0, 0, 1))), 1) and close((q - at.multVec(V(7, 3, 6))).dot(n), 0),
          "a component's face gives its plane in the assembly", (q, n))
    App.closeDocument(doc.Name)


def replacing(tools, host):
    doc, asm = assembly("Replace")
    plate = part(doc, "PlateSrc", Part.makeBox(40, 40, 5).cut(Part.makeCylinder(4, 5, V(28, 12, 0))))
    pin = part(doc, "PinSrc", Part.makeCylinder(4, 20))
    long_pin = part(doc, "LongPin", Part.makeCylinder(4, 50))
    ball = part(doc, "Wire", Part.Wire(Part.makeCircle(3)))
    p = component(doc, asm, "Plate", plate)
    a, b = (component(doc, asm, n, pin, App.Placement(V(x, 0, 0), App.Rotation())) for n, x in (("PinA", 60), ("PinB", 80)))
    host.fix_component(doc, asm, p)
    made, notes = host.apply_fit(doc, asm, a, face(a, bore(4)), p, face(p, bore(4)))
    joints = len(host.joints(asm))
    labels = [o for _l, o in tools.replaceable_with(doc)]
    check(long_pin in labels and asm not in labels and ball not in labels and p not in labels,
          "the parts offered are solids, not the assembly, its components or wires", [o.Name for o in labels])
    check(len(tools.occurrences(asm, a)) == 2, "both pins are found as occurrences")
    out, notes = tools.replace(doc, asm, [a], long_pin)
    check(out == [a] and close(a.Shape.Volume, 16 * math.pi * 50) and close(a.Placement.Base.x, 28)
          and len(host.joints(asm)) == joints and not notes, "replaced in place, with its constraints",
          (a.Placement, notes))
    check(b.LinkedObject is pin, "the other pin stays")
    check("already" in refused(lambda: tools.replace(doc, asm, [a], long_pin)), "the same part again is refused")
    check("contains" in refused(lambda: tools.replace(doc, asm, [b], asm)), "the assembly inside itself is refused")
    square = part(doc, "Square", Part.makeBox(8, 8, 20))
    _out, notes = tools.replace(doc, asm, [a], square)
    check(notes, "constraints that no longer fit the new part are named", notes)
    tools.replace(doc, asm, [a], pin, keep_joints=False)
    check(len(host.joints(asm)) < joints and any(host.is_grounded_joint(j) for j in host.joints(asm)),
          "without Maintain Relationships they are deleted, the others stay", len(host.joints(asm)))
    own = asm.newObject("Part::Feature", "Direct")
    own.Shape = Part.makeBox(5, 5, 5)
    own.Placement = App.Placement(V(1, 2, 3), App.Rotation())
    doc.recompute()
    host.fix_component(doc, asm, own)
    out, _notes = tools.replace(doc, asm, [own], long_pin)
    check(out[0].LinkedObject is long_pin and out[0].Placement.Base == V(1, 2, 3) and own not in asm.Group
          and out[0].Name in host.diagnose(doc, asm)["grounded"], "a part placed directly is replaced too, still fixed",
          (out[0].Placement, host.diagnose(doc, asm)["grounded"]))
    App.closeDocument(doc.Name)


def reference_sets(tools):
    doc, asm = assembly("Sets")
    body = doc.addObject("PartDesign::Body", "Bracket")
    sketch = body.newObject("Sketcher::SketchObject", "Sketch")
    sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 10), False)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile, pad.Length = sketch, 5
    datum = body.newObject("PartDesign::Plane", "Datum")
    doc.recompute()
    round_ = body.newObject("PartDesign::Fillet", "Round")
    round_.Base, round_.Radius = (pad, ["Edge1"]), 1
    doc.recompute()
    a, b = component(doc, asm, "One", body), component(doc, asm, "Two", body, App.Placement(V(50, 0, 0), App.Rotation()))
    also = tools.show_set(asm, a, "Entire Part")
    check(sketch.Visibility and datum.Visibility and round_.Visibility and not pad.Visibility,
          "Entire Part shows sketches and datums, and the result, not the features before it",
          [(o.Name, o.Visibility) for o in body.Group])
    also = tools.show_set(asm, a, "Model")
    check(not sketch.Visibility and not datum.Visibility and round_.Visibility and also == [b]
          and tools.shown_set(b) == "Model", "Model shows the solid, and says who changes with it", also)
    tools.show_set(asm, a, "Empty")
    check(not a.Visibility and b.Visibility and round_.Visibility and tools.shown_set(b) == "Model",
          "Empty hides this component only")
    tools.define_set(body, "Mating", [sketch, round_])
    tools.show_set(asm, a, "Mating")
    check(a.Visibility and sketch.Visibility and not datum.Visibility and "Mating" in tools.set_names(b),
          "a set of its own shows its members", [(o.Name, o.Visibility) for o in body.Group])
    check("not in" in refused(lambda: tools.define_set(body, "Wrong", [asm])), "members must be in the part")
    check("cannot" in refused(lambda: tools.define_set(body, "Model", [sketch])), "Model cannot be redefined")
    tools.define_set(body, "Mating", None)
    check("Mating" not in tools.set_names(a), "and it can be deleted")
    App.closeDocument(doc.Name)


def arrangements(tools, host):
    doc, asm = assembly("Arrange")
    base = part(doc, "BaseSrc", Part.makeBox(50, 50, 5))
    lid = part(doc, "LidSrc", Part.makeBox(50, 50, 3))
    a, b = component(doc, asm, "Base", base), component(doc, asm, "Lid", lid, App.Placement(V(0, 0, 40), App.Rotation()))
    host.fix_component(doc, asm, a)
    top = face(a, lambda f: f.normalAt(0, 0).z > 0.9)
    under = face(b, lambda f: f.normalAt(0, 0).z < -0.9)
    joint, notes = host.create_joint(doc, asm, "Distance", [a, [top, top]], [b, [under, under]], distance=0)
    check(joint is not None and close(b.Placement.Base.z, 5), "the lid lies on the base", (notes, b.Placement))
    store = tools.arrangements(asm)
    check(store.names() == ["Default"] and store.active == "Default", "an assembly starts with Default")
    tools.new_arrangement(asm, "Open")
    joint.Distance = 30
    host._solve(doc, asm)
    up = b.Placement.Base.z
    notes = tools.activate(asm, "Default")
    check(close(b.Placement.Base.z, 5) and close(joint.Distance.Value if hasattr(joint.Distance, "Value")
                                                 else joint.Distance, 0) and not notes,
          "back to Default: the constraint's value and the place", (b.Placement, joint.Distance, notes))
    notes = tools.activate(asm, "Open")
    check(close(b.Placement.Base.z, up) and abs(up - 5) > 20 and not notes,
          "Open has what was changed while it was active", (b.Placement, up, notes))
    base.Placement = App.Placement(V(5, 0, 0), App.Rotation())
    tools.activate(asm, "Default")
    check(base.Placement.Base.x == 5, "what is not a component is left alone")
    store = tools.arrangements(asm)
    store.rename("Open", "Service")
    tools.keep_arrangements(asm, store)
    check(tools.arrangements(asm).names() == ["Default", "Service"], "renamed")
    check("active" in refused(lambda: tools.arrangements(asm).delete("Default")), "the active one cannot be deleted")
    check("already" in refused(lambda: tools.new_arrangement(asm, "Service")), "a name is used once")
    # a file of version 0.2.0 kept every object of the document, in an object of its own
    doc2, asm2 = assembly("Old")
    src = part(doc2, "Src", Part.makeBox(1, 1, 1))
    c = component(doc2, asm2, "C", src)
    old = doc2.addObject("App::FeaturePython", "NXArrangementsStore")
    old.addProperty("App::PropertyString", "ArrangementJson", "NXStyle", "")
    old.ArrangementJson = json.dumps({"active": "Shut", "arrangements": {
        "Shut": {"placements": {"C": [0, 0, 0, 0, 0, 0, 1], "Src": [9, 9, 9, 0, 0, 0, 1]}},
        "Wide": {"placements": {"C": [7, 0, 0, 0, 0, 0, 1], "Src": [9, 9, 9, 0, 0, 0, 1]}}}})
    tools.activate(asm2, "Wide")
    check(close(c.Placement.Base.x, 7) and src.Placement.Base.x == 0, "arrangements of a 0.2.0 file still work",
          (c.Placement, src.Placement))
    App.closeDocument(doc2.Name)
    App.closeDocument(doc.Name)


def freedom(tools, host):
    doc, asm = assembly("Freedom")
    plate = part(doc, "PlateSrc", Part.makeBox(40, 40, 5).cut(Part.makeCylinder(4, 5, V(28, 12, 0))))
    pin = part(doc, "PinSrc", Part.makeCylinder(4, 20))
    part(doc, "Bystander", Part.makeBox(3, 3, 3))
    p, a = component(doc, asm, "Plate", plate), component(doc, asm, "Pin", pin, App.Placement(V(60, 9, 3), App.Rotation()))
    host.fix_component(doc, asm, p)
    found = tools.motion(doc, asm)
    check(found["total"] == 6 and set(found["parts"]) == {"Plate", "Pin"}, "one fixed part, one free: 6", found)
    host.apply_fit(doc, asm, a, face(a, bore(4)), p, face(p, bore(4)))
    found = tools.motion(doc, asm)["parts"]["Pin"]
    point, way = found["turns"][0]
    check(found["dof"] == 2 and close(abs(found["slides"][0][2]), 1) and close(abs(way[2]), 1)
          and close(point[0], 28, 1e-4) and close(point[1], 12, 1e-4),
          "a pin in its hole slides along and turns about the hole's axis", found)
    rows = {r["name"]: r["dof"] for r in host.diagnose(doc, asm)["components"]}
    check(rows == {"Plate": 0, "Pin": 2}, "the navigator shows the same", rows)
    App.closeDocument(doc.Name)
    # a loop: four pins in a plane leave one motion, where a count of joints finds none
    doc, asm = assembly("FourBar")
    corners = [V(0, 0, 0), V(10, 30, 0), V(60, 40, 0), V(70, 0, 0)]
    bars = []
    for i, name in enumerate(("Ground", "Crank", "Coupler", "Rocker")):
        s, e = corners[i - 1], corners[i]
        length = (e - s).Length
        bar = Part.makeBox(length, 6, 4, V(0, -3, 0))
        for x in (0, length):
            bar = bar.fuse(Part.makeCylinder(6, 4, V(x, 0, 0)))
        for x in (0, length):
            bar = bar.cut(Part.makeCylinder(2, 4, V(x, 0, 0)))
        turn = App.Rotation(V(0, 0, 1), math.degrees(math.atan2((e - s).y, (e - s).x)))
        bars.append(component(doc, asm, name, part(doc, name + "Src", bar), App.Placement(s, turn)))
    host.fix_component(doc, asm, bars[0])

    def rim(comp, at):
        return next(f"Edge{k}" for k, e in enumerate(comp.Shape.Edges, 1) if type(e.Curve).__name__ == "Circle"
                    and abs(e.Curve.Radius - 2) < 1e-6 and (e.Curve.Center - at).Length < 1e-6)
    rims = [(rim(bars[i], corners[i]), rim(bars[(i + 1) % 4], corners[i])) for i in range(4)]    # joining moves them
    places = [b.Placement for b in bars]
    for i in range(4):
        one, two, (e1, e2) = bars[i], bars[(i + 1) % 4], rims[i]
        host.create_joint(doc, asm, "Revolute", [one, [e1, e1]], [two, [e2, e2]])
    for bar, place in zip(bars, places):       # joining stretches the chain out before the last joint closes it
        bar.Placement = place
    host._solve(doc, asm)
    found = tools.motion(doc, asm)
    check(found["total"] == 1 and [found["parts"][b.Name]["dof"] for b in bars] == [0, 1, 1, 1],
          "a four-bar linkage has one degree of freedom", found)
    states = [(r["label"], r["status"]) for r in host.diagnose(doc, asm)["constraints"]]
    check(all(s == "satisfied" for _l, s in states), "and none of its joints is redundant", states)
    App.closeDocument(doc.Name)


def main():
    from nxstyle import assembly_host as host, assembly_tools as tools
    for job in (lambda: mirrors(tools), lambda: replacing(tools, host), lambda: reference_sets(tools),
                lambda: arrangements(tools, host), lambda: freedom(tools, host)):
        try:
            job()
        except Exception:
            check(False, "ran to the end", traceback.format_exc())


try:
    main()
except Exception:
    check(False, "ran to the end", traceback.format_exc())
LOG.close()
os._exit(1 if failures else 0)
