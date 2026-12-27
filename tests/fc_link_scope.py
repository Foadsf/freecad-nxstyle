# SPDX-License-Identifier: LGPL-2.1-or-later
"""Volume claims and clearance sets name parts inside an assembly without a warning (run with freecadcmd; not
part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_link_scope.py

FreeCAD warns at every recompute of an object whose plain link goes into an assembly or App::Part the object is
not in ("out of the allowed scope"). What FreeCAD prints is captured; a plain link is the control that must be
caught. A file saved with the plain properties must open with the same links and then stay quiet. Prints one line
per check, writes them to results.txt, exits non-zero when one fails.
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
    TMP = tempfile.mkdtemp(prefix="nxstyle-scope-")
    OLD = {"Members": "App::PropertyLinkList", "Source": "App::PropertyLink", "Objects": "App::PropertyLinkList",
           "SecondObjects": "App::PropertyLinkList"}


    def warnings(fn):
        """What FreeCAD prints about link scopes while fn runs."""
        path = os.path.join(TMP, "console.txt")
        sys.stdout.flush()
        sys.stderr.flush()
        keep = os.dup(1), os.dup(2)
        with open(path, "wb") as f:
            os.dup2(f.fileno(), 1)
            os.dup2(f.fileno(), 2)
            try:
                fn()
                App.Console.PrintMessage("\n")
            finally:
                sys.stdout.flush()
                os.dup2(keep[0], 1)
                os.dup2(keep[1], 2)
                os.close(keep[0])
                os.close(keep[1])
        with open(path, encoding="utf-8", errors="replace") as f:
            return [line.strip() for line in f if "allowed scope" in line]


    def recompute(doc):
        for o in doc.Objects:
            o.touch()
        doc.recompute()


    def names(objs):
        return [o.Name for o in objs]


    for container in ("App::Part", "Assembly::AssemblyObject"):
        doc = App.newDocument("Scope")
        empty = claims.create(doc, "Early")                    # a claim that comes before its members in the file
        asm = doc.addObject(container, "Asm")
        asm.Placement.Base = App.Vector(100, 0, 0)
        a = doc.addObject("Part::Box", "A")
        b = doc.addObject("App::Link", "B")
        b.LinkedObject = a
        b.Placement.Base = App.Vector(0, 50, 0)
        asm.addObject(a)
        asm.addObject(b)
        doc.recompute()
        control = doc.addObject("App::FeaturePython", "Control")
        control.addProperty("App::PropertyLink", "Part")
        control.Part = a
        got = warnings(lambda: recompute(doc))
        check(any("'Control'" in w for w in got), f"{container}: FreeCAD's warning is captured (control)", got)
        doc.removeObject("Control")

        made = {}

        def make():
            empty.Members = [a, b]
            made["claim"] = claims.create(doc, "Box", [b], source=a)
            made["set"] = clearance.create(doc, [a], [b])
            recompute(doc)
            claims.check(doc)
            clearance.perform(made["set"])

        got = warnings(make)
        check(not got, f"{container}: claims and clearance sets on parts inside it, no warning", got)
        claim, cset = made["claim"], made["set"]
        check(names(claim.OutList).count("B") == 1 and claim in a.InList, f"{container}: the claim depends on its parts",
              names(claim.OutList))
        at = claims.global_shape(claim).BoundBox
        check((round(at.XMin, 6), round(at.YMin, 6)) == (100, 0), f"{container}: the claim sits on its Source", at)

        # the same document as an earlier NX-Style saved it: plain link properties
        for o in (empty, claim, cset):
            for prop, kind in OLD.items():
                if prop in o.PropertiesList:
                    value = getattr(o, prop)
                    o.removeProperty(prop)
                    o.addProperty(kind, prop, "Old")
                    setattr(o, prop, value)
        path = os.path.join(TMP, "old.FCStd")
        doc.saveAs(path)
        App.closeDocument(doc.Name)

        for when in ("a file of an earlier version", "the same file saved again"):
            doc = App.openDocument(path)
            early, claim, cset = (doc.getObject(n) for n in ("VolumeClaim", "VolumeClaim001", "ClearanceSet"))
            links = (names(early.Members), early.Source, names(claim.Members), claim.Source and claim.Source.Name,
                     names(cset.Objects), names(cset.SecondObjects))
            check(links == (["A", "B"], None, ["B"], "A", ["A"], ["B"]), f"{container}, {when}: opens with its links",
                  links)
            got = warnings(lambda: recompute(doc))
            check(not got, f"{container}, {when}: no warning", got)
            doc.save()
            App.closeDocument(doc.Name)
    for d in list(App.listDocuments()):
        App.closeDocument(d)


try:
    main()
except Exception:
    check(False, "the script ran", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
