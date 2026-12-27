# SPDX-License-Identifier: LGPL-2.1-or-later
"""The checks measure parts where they are now, without a recompute (run with freecadcmd; not part of the unit
tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_moved_parts.py

FreeCAD keeps the compound of a container (an assembly, an App::Part, a link to one, a link array) until the
document is recomputed, so a part moved inside it was measured where it had been. Each case measures, moves one
thing without a recompute (as dragging in an assembly does), measures again and compares with what a recompute
gives. Measuring must not touch the document. Prints one line per check, writes them to results.txt, exits
non-zero when one fails.
"""
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import claims, clearance  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def main():
    def x_range(o):
        b = claims.global_shape(o).BoundBox
        return round(b.XMin, 6), round(b.XMax, 6)


    def box(doc, name, x=0):
        b = doc.addObject("Part::Box", name)
        b.Length = b.Width = b.Height = 10
        b.Placement.Base = App.Vector(x, 0, 0)
        return b


    def link(doc, name, target, container=None):
        lk = doc.addObject("App::Link", name)
        lk.LinkedObject = target
        if container is not None:
            container.addObject(lk)
        return lk


    # a sub-assembly (its pin is a link) in its own document, a machine that links it, alone and inside an assembly
    TMP = tempfile.mkdtemp(prefix="nxstyle-moved-")
    sub_doc = App.newDocument("MovedSub")
    sub_doc.saveAs(os.path.join(TMP, "MovedSub.FCStd"))
    source = box(sub_doc, "Source")
    sub = sub_doc.addObject("App::Part", "Sub")
    pin = link(sub_doc, "Pin", source, sub)
    sub_doc.recompute()
    sub_doc.save()

    doc = App.newDocument("MovedTop")
    doc.saveAs(os.path.join(TMP, "MovedTop.FCStd"))
    free = link(doc, "Free", sub)
    machine = doc.addObject("App::Part", "Machine")
    machine.Placement.Base = App.Vector(1000, 0, 0)
    inner = link(doc, "Inner", sub, machine)
    local = box(doc, "Local")
    module = doc.addObject("App::Part", "Module")
    module.addObject(local)
    array = link(doc, "Array", local)
    array.ElementCount = 2
    array.ShowElement = True
    wall = box(doc, "Wall", 200)
    doc.recompute()
    array.ElementList[1].Placement.Base = App.Vector(20, 0, 0)
    doc.recompute()

    watched = (free, machine, inner, module, array)
    cset = clearance.create(doc, [free, wall])
    clearance.perform(cset)
    check(not clearance.is_stale(cset), "a clearance set is up to date after Perform Analysis")


    def moved(what, o, dx, want):
        """Moves o by dx without a recompute; want: the X range each container named must then have."""
        for d in (sub_doc, doc):
            d.recompute()
        for w in watched:                                    # FreeCAD keeps every compound now
            claims.global_shape(w)
        o.Placement.Base = o.Placement.Base + App.Vector(dx, 0, 0)
        touched = [q.Name for d in (sub_doc, doc) for q in d.Objects if "Touched" in q.State]
        now = {w.Name: x_range(w) for w in watched}
        after = [q.Name for d in (sub_doc, doc) for q in d.Objects if "Touched" in q.State]
        got = {n: now[n] for n in want}
        check(got == want, f"{what}: measured where it is, before any recompute", f"{got}, want {want}")
        check(after == touched, f"{what}: measuring touches nothing", (touched, after))
        for d in (sub_doc, doc):
            for q in d.Objects:
                q.touch()
            d.recompute()
        again = {w.Name: x_range(w) for w in watched}
        check(now == again, f"{what}: a recompute changes nothing", f"{now}, then {again}")


    moved("a link inside a sub-assembly of another document", pin, 195,
          {"Free": (195, 205), "Inner": (1195, 1205), "Machine": (1195, 1205)})
    pin.Placement.Base = App.Vector(0, 0, 0)
    moved("a link inside an assembly", inner, 50, {"Machine": (1050, 1060), "Inner": (1050, 1060)})
    moved("the link to a sub-assembly", free, 30, {"Free": (30, 40)})
    free.Placement.Base = App.Vector(0, 0, 0)
    moved("a part inside an App::Part", local, 7, {"Module": (7, 17)})
    moved("an element of a link array", array.ElementList[1], 60, {"Array": (0, 90)})

    # the pin into the wall: the pair (Simple Interference) and the clearance set's results
    for d in (sub_doc, doc):
        d.recompute()
    clearance.perform(cset)
    pair = clearance.analyse_pair(free, wall, clearance.solid_of(free), clearance.solid_of(wall), 0.0)
    check(pair is None and not clearance.is_stale(cset), "the pin is clear of the wall", pair)
    pin.Placement.Base = App.Vector(195, 0, 0)
    pair = clearance.analyse_pair(free, wall, clearance.solid_of(free), clearance.solid_of(wall), 0.0)
    check(pair is not None and pair[0]["kind"] == "hard" and abs(pair[0]["volume"] - 500) < 1e-6,
          "the pin moved into the wall is found at once, 500 mm³", pair and pair[0])
    check(clearance.is_stale(cset), "the clearance set's results are out of date at once")
    for d in list(App.listDocuments()):
        App.closeDocument(d)


try:
    main()
except Exception:
    check(False, "the script ran", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
