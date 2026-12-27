# SPDX-License-Identifier: LGPL-2.1-or-later
"""The synchronous and design commands as a user meets them, in the real window: open the command, select, see the
preview, OK; then undo, edit, cancel, delete, save and reopen. On a Body and on an imported solid. What counts is what
the view draws, not that a shape was computed.

    python launch_nx.py --run tests/fc_direct_ui.py
"""

import math
import os
import sys
import tempfile
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui
import Part
from pivy import coin
from PySide import QtCore, QtGui, QtWidgets

V = App.Vector
failures = []
passed = 0


def check(ok, what, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        failures.append(what)
        print(f"FAIL {what}  -- {detail}", flush=True)


def close(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 20)
        if time.monotonic() >= end:
            return


modal = []


def close_modal():
    w = QtWidgets.QApplication.activeModalWidget()
    if w is not None:
        modal.append(w.windowTitle() or type(w).__name__)
        w.close()


def drawn(obj):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of what the view shows of obj, or None when it draws nothing."""
    view = Gui.getDocument(obj.Document.Name).ActiveView.getViewer().getSoRenderManager()
    act = coin.SoGetBoundingBoxAction(view.getViewportRegion())
    act.apply(obj.ViewObject.RootNode)
    box = act.getBoundingBox()
    if box.isEmpty():
        return None
    lo, hi = box.getMin().getValue(), box.getMax().getValue()
    return (*lo, *hi)


def shows(obj):
    """Whether the view draws obj, as large as its shape is."""
    box, b = drawn(obj), obj.Shape.BoundBox
    if box is None:
        return False
    return all(abs(p - q) < 0.6 for p, q in zip(box, (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)))


def flat(shape, x=None, y=None, z=None, n=0):
    hits = [f"Face{i}" for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Plane"
            and all(want is None or abs(have - want) < 1e-6 for have, want in zip(
                (f.BoundBox.XMin, f.BoundBox.YMin, f.BoundBox.ZMin), (x, y, z)))
            and all(want is None or abs(have - want) < 1e-6 for have, want in zip(
                (f.BoundBox.XMax, f.BoundBox.YMax, f.BoundBox.ZMax), (x, y, z)))]
    return hits[n]


def round_face(shape, radius):
    return next(f"Face{i}" for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6)


def edge(shape, x=None, y=None, z=None):
    return next(f"Edge{i}" for i, e in enumerate(shape.Edges, 1) if all(
        want is None or (abs(lo - want) < 1e-6 and abs(hi - want) < 1e-6) for want, lo, hi in (
            (x, e.BoundBox.XMin, e.BoundBox.XMax), (y, e.BoundBox.YMin, e.BoundBox.YMax),
            (z, e.BoundBox.ZMin, e.BoundBox.ZMax))))


def part(kind):
    """A 40 x 30 x 20 block with an 8 mm and a 6 mm hole and one 3 mm blend: a Body, or an imported solid."""
    doc = App.newDocument("Direct")
    doc.UndoMode = 1
    if kind == "body":
        body = doc.addObject("PartDesign::Body", "Body")
        box = body.newObject("PartDesign::AdditiveBox", "Block")
        box.Length, box.Width, box.Height = 40, 30, 20
        for name, r, x in (("Drill", 4, 10), ("Drill2", 3, 28)):
            c = body.newObject("PartDesign::SubtractiveCylinder", name)
            c.Radius, c.Height, c.Placement = r, 20, App.Placement(V(x, 15, 0), App.Rotation())
        doc.recompute()
        f = body.newObject("PartDesign::Fillet", "Round")
        f.Base, f.Radius = (c, [edge(c.Shape, x=40, y=30)]), 3
        doc.recompute()
        for o in body.Group:
            o.ViewObject.Visibility = o is f
        top, tip = body, f
    else:
        s = Part.makeBox(40, 30, 20)
        for r, x in ((4, 10), (3, 28)):
            s = s.cut(Part.makeCylinder(r, 20, V(x, 15, 0)))
        s = s.makeFillet(3, [s.getElement(edge(s, x=40, y=30))])
        top = tip = doc.addObject("Part::Feature", "Imported")
        tip.Shape = s
    sketch = doc.addObject("Part::Feature", "Outline")
    sketch.Shape = Part.makePolygon([V(16, 3, 30), V(24, 3, 30), V(24, 8, 30), V(16, 8, 30), V(16, 3, 30)])
    line = doc.addObject("Part::Feature", "Line")
    line.Shape = Part.makeLine(V(20, -5, 30), V(20, 35, 30))
    doc.recompute()
    pump()
    return doc, top, tip


shared = {}


def shared_part(kind):
    """One part for all commands: each case ends with an undo that must bring it back as it was."""
    if kind in shared and shared[kind][0].Name in App.listDocuments():
        App.setActiveDocument(shared[kind][0].Name)
        return shared[kind]
    doc, top, tip = part(kind)
    other = doc.addObject("Part::Feature", "Line2")
    other.Shape = Part.makeLine(V(20, -3, -5), V(20, -3, 25))
    for label, at, way in (("Wall", V(-3, 0, 0), V(1, 0, 0)), ("Front", V(0, -4, 0), V(0, 1, 0))):
        doc.addObject("Part::Feature", label).Shape = Part.makePlane(5, 5, at, way)
    doc.recompute()
    doc.clearUndos()
    shared[kind] = doc, top, tip
    return shared[kind]


def pick(doc, top, tip, sub, other=None):
    if other is not None:
        Gui.Selection.addSelection(doc.Name, other, sub)
    else:
        Gui.Selection.addSelection(doc.Name, top.Name, (tip.Name + "." if top is not tip else "") + sub)
    pump(0.02)


def button(which):
    from nxstyle.qt import dialog_button
    from nxstyle import feature_ui
    return dialog_button(which, feature_ui.current().form)


VOLUME = 40 * 30 * 20 - 25 * math.pi * 20 - (9 - 9 * math.pi / 4) * 20
Q = 1 - math.pi / 4

# command: ([steps: (collector to make active, FaceN chooser or (object, sub))], values, the volume it gives)
CASES = {
    "NXStyle_PullFace": ([(None, lambda s: flat(s, z=20))], {"Distance": 5}, VOLUME * 25 / 20),
    "NXStyle_OffsetRegion": ([(None, lambda s: round_face(s, 4))], {"Distance": 1},
                             VOLUME + (16 - 9) * math.pi * 20),
    "NXStyle_MoveFace": ([(None, lambda s: round_face(s, 4)), ("vector", lambda s: flat(s, x=0))], {"Distance": 3},
                         VOLUME),
    "NXStyle_ReplaceFace": ([(None, lambda s: flat(s, x=0)), ("replacement", ("Wall", "Face1"))],
                            {"Offset": 2}, VOLUME + 5 * 30 * 20),
    "NXStyle_ResizeHole": ([(None, lambda s: round_face(s, 4))], {"Diameter": 10}, VOLUME - 9 * math.pi * 20),
    "NXStyle_ResizeBlend": ([(None, lambda s: blend(s))], {"Radius": 6},
                            VOLUME - (36 - 9) * Q * 20),
    "NXStyle_DeleteFace": ([(None, lambda s: round_face(s, 4))], {}, VOLUME + 16 * math.pi * 20),
    "NXStyle_MakeCoplanar": ([(None, lambda s: flat(s, y=0)), ("stationary", ("Front", "Face1"))], {"Offset": 1},
                             VOLUME + 5 * 40 * 20),
    "NXStyle_MakeCoaxial": None,
    "NXStyle_DivideFace": ([(None, lambda s: flat(s, y=0)), ("dividers", ("Line2", "Edge1"))], {}, VOLUME),
    "NXStyle_Emboss": ([(None, ("Outline", "")), (None, lambda s: flat(s, z=20))], {"Height": 2}, VOLUME + 80),
    "NXStyle_VariableBlend": ([(None, lambda s: edge(s, y=0, z=20))], {"StartRadius": 1, "EndRadius": 2},
                              VOLUME - Q * 40 * 7 / 3),
}


def blend(shape):
    return next(f"Face{i}" for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 3) < 1e-6 and f.BoundBox.XMax > 39)


def one_command(name, kind):
    from nxstyle import direct_feature as df, feature_ui
    steps, values, volume = CASES[name]
    say = f"{name[8:]} on a {kind}"
    doc, top, tip = shared_part(kind)
    count, steps_before = len(doc.Objects), len(doc.UndoNames)
    Gui.Selection.clearSelection()
    modal.clear()
    Gui.runCommand(name)
    pump()
    panel = feature_ui.current()
    check(panel is not None and Gui.Control.activeDialog() and not modal, f"{say}: opens with nothing selected",
          (panel, modal))
    if panel is None:
        return
    check(not button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), f"{say}: OK waits for the selection")
    for key, sub in steps:
        if key is not None:
            panel.activate(key)
        if callable(sub):
            pick(doc, top, tip, sub(tip.Shape))
        else:
            pick(doc, top, tip, sub[1], other=sub[0])
    for prop, value in values.items():
        w = panel.fields[prop]
        w.set_value_mm(value) if hasattr(w, "set_value_mm") else w.setValue(value)
    panel._poll(force=True)
    pump()
    f = panel.feature()
    check(panel.error is None and f is not None and close(f.Shape.Volume, volume), f"{say}: previews the result",
          (panel.error, f and f.Shape.Volume, volume, panel.refused))
    check(f is not None and shows(f) and f.ViewObject.Visibility and not tip.ViewObject.Visibility,
          f"{say}: the preview is drawn in place of the part", f and drawn(f))
    ok = button(QtWidgets.QDialogButtonBox.Ok)
    if panel.error is not None or f is None or not ok.isEnabled():
        check(False, f"{say}: OK", panel.error)
        panel.cancel()
        return
    ok.click()
    pump()
    made = [o for o in doc.Objects if df.is_direct(o)]
    check(len(made) == 1 and not Gui.Control.activeDialog() and len(doc.UndoNames) == steps_before + 1,
          f"{say}: OK makes one feature and one undo step", (len(made), doc.UndoNames[:3]))
    f = made[0]
    body = df.body_of(tip)
    whole = body if body is not None else f
    check(close(whole.Shape.Volume, volume) and shows(whole if body is None else f) and (
        body is None or (body.Tip is f and f in body.Group)), f"{say}: it is the part now", whole.Shape.Volume)
    # Edit Parameters, changed and cancelled
    Gui.Selection.clearSelection()
    f.ViewObject.doubleClicked() if hasattr(f.ViewObject, "doubleClicked") else f.ViewObject.Proxy.doubleClicked(
        f.ViewObject)
    pump()
    panel = feature_ui.current()
    check(panel is not None and panel.edit and all(
        abs((panel.values()[p] or 0) - v) < 1e-9 for p, v in values.items())
        and [len(p) for p in panel.picks.values()].count(0) <= len(panel.picks) - 1,
        f"{say}: a double click reopens it as it was", panel and (panel.values(), panel.picks))
    if panel is not None:
        first = next(iter(values), None)
        if first is not None:
            panel.fields[first].set_value_mm(values[first] * 0.8)
            panel._poll(force=True)
        panel.cancel()
        pump()
        check(close(whole.Shape.Volume, volume) and f.ViewObject.Visibility, f"{say}: Cancel leaves it as it was",
              whole.Shape.Volume)
    doc.undo()
    doc.recompute()
    pump()
    check(len(doc.Objects) == count and tip.ViewObject.Visibility and shows(tip)
          and (body is None or body.Tip is tip), f"{say}: one undo brings the part back",
          (len(doc.Objects) - count, tip.ViewObject.Visibility, body and body.Tip.Name))
    doc.clearUndos()


def make_coaxial(kind):
    """A counterbore moved onto the axis of the bore: two depths, so the faces do not cut each other."""
    from nxstyle import direct_feature as df, feature_ui
    doc = App.newDocument("Coaxial")
    s = Part.makeBox(60, 50, 20).cut(Part.makeCylinder(5, 10, V(25, 25, 10))).cut(Part.makeCylinder(3, 8, V(40, 30, 0)))
    if kind == "body":
        top = doc.addObject("PartDesign::Body", "Body")
        src = doc.addObject("Part::Feature", "Src")
        src.Shape = s
        top.BaseFeature = src
        doc.recompute()
        tip = top.Tip
        src.ViewObject.Visibility = False
    else:
        top = tip = doc.addObject("Part::Feature", "Imported")
        tip.Shape = s
        doc.recompute()
    Gui.runCommand("NXStyle_MakeCoaxial")
    pump()
    pick(doc, top, tip, round_face(tip.Shape, 3))
    pick(doc, top, tip, round_face(tip.Shape, 5))
    panel = feature_ui.current()
    panel._poll(force=True)
    f = panel.feature()
    c = f.Shape.getElement(round_face(f.Shape, 3)).Surface.Center if f is not None and panel.error is None else V()
    check(close(c.x, 25) and close(c.y, 25) and shows(f), f"MakeCoaxial on a {kind}: the hole is on the bore's axis",
          (panel.error, c))
    panel.accept()
    Gui.Control.closeDialog()
    pump()
    check(len([o for o in doc.Objects if df.is_direct(o)]) == 1, f"MakeCoaxial on a {kind}: OK")
    App.closeDocument(doc.Name)


def curves_and_sheets():
    """The commands that make something of their own."""
    from nxstyle import feature_ui
    for name, kind, steps, values, measure, want in (
            ("NXStyle_Tube", "None", [(None, ("Line", ""))], {"OuterDiameter": 6, "InnerDiameter": 4},
             "Volume", 5 * math.pi * 40),
            ("NXStyle_LawExtension", None, [(None, lambda s: edge(s, x=0, z=20)), (None, lambda s: flat(s, z=20))],
             {"StartLength": 10, "EndLength": 20}, "Area", 450),
            ("NXStyle_DerivedCurves", "Isoparametric Curve", [(None, lambda s: round_face(s, 4))], {"Number": 3},
             "Length", 3 * 20),
            ("NXStyle_DerivedCurves", "Section Curve", [(None, "whole")], {"Number": 3}, None, 0),
            ("NXStyle_DerivedCurves", "Project Curve", [(None, ("Line", "")), (None, lambda s: flat(s, z=20))], {},
             "Length", 30),
            ("NXStyle_ClothoidCurve", None, [], {"Constant": 30, "ArcLength": 40}, "Length", 40)):
        say = f"{name[8:]}{' ' + kind if kind else ''}"
        doc, top, tip = part("body")
        Gui.Selection.clearSelection()
        Gui.runCommand(name)
        pump()
        panel = feature_ui.current()
        if panel is None:
            check(False, f"{say}: opens")
            continue
        if kind is not None:
            panel.type_list.setCurrentIndex(panel.type_list.findData(kind))
            panel._type_chosen(kind)
        for _key, sub in steps:
            if sub == "whole":
                Gui.Selection.addSelection(doc.Name, top.Name)
            elif callable(sub):
                pick(doc, top, tip, sub(tip.Shape))
            else:
                pick(doc, top, tip, sub[1], other=sub[0])
        for prop, value in values.items():
            w = panel.fields[prop]
            w.set_value_mm(value) if hasattr(w, "set_value_mm") else w.setValue(value)
        panel._poll(force=True)
        pump()
        f = panel.feature()
        have = getattr(f.Shape, measure) if f is not None and measure else 0
        check(panel.error is None and f is not None and close(have, want), f"{say}: makes it",
              (panel.error, have, want, panel.refused))
        check(f is not None and drawn(f) is not None and tip.ViewObject.Visibility, f"{say}: is drawn beside the part",
              f and drawn(f))
        panel.cancel()
        pump()
        check(not [o for o in doc.Objects if o.TypeId == "Part::FeaturePython"], f"{say}: Cancel leaves nothing")
        App.closeDocument(doc.Name)
        pump(0.01)


def tube_types():
    """Tube: from a solid of its own to a feature of the Body and back, while the dialog is open."""
    from nxstyle import feature_ui
    doc, top, tip = part("body")
    path = doc.addObject("Part::Feature", "Way")
    path.Shape = Part.makeLine(V(20, 5, -5), V(20, 5, 25))
    doc.recompute()
    Gui.runCommand("NXStyle_Tube")
    pump()
    panel = feature_ui.current()
    panel.type_list.setCurrentIndex(0)
    panel._type_chosen("None")
    pick(doc, top, tip, "", other="Way")
    panel.fields["OuterDiameter"].set_value_mm(4)
    panel.fields["InnerDiameter"].set_value_mm(0)
    panel._poll(force=True)
    own = panel.feature()
    check(own is not None and own.TypeId == "Part::FeaturePython", "Tube with Boolean None is a solid of its own")
    panel.type_list.setCurrentIndex(2)
    panel._type_chosen("Subtract")
    check(panel.active == "target" and panel.error is not None, "Subtract asks for the target", (panel.active, panel.error))
    Gui.Selection.addSelection(doc.Name, top.Name)
    pump()
    f = panel.feature()
    check(panel.error is None and f.TypeId == "PartDesign::FeaturePython" and top.Tip is f
          and close(top.Shape.Volume, VOLUME - 4 * math.pi * 20) and shows(f), "and cuts it out of the Body",
          (panel.error, top.Shape.Volume))
    panel.type_list.setCurrentIndex(0)
    panel._type_chosen("None")
    check(top.Tip is tip and tip.ViewObject.Visibility and panel.feature().TypeId == "Part::FeaturePython",
          "back to None gives the Body back", (top.Tip.Name, tip.ViewObject.Visibility))
    panel.cancel()
    pump()
    App.closeDocument(doc.Name)


def picks_on_the_preview():
    """The preview hides the part: a second pick lands on it, and must reach the part's own face or edge."""
    from nxstyle import feature_ui
    for kind in ("body", "solid"):
        doc, top, tip = part(kind)
        Gui.runCommand("NXStyle_ResizeHole")
        pump()
        panel = feature_ui.current()
        pick(doc, top, tip, round_face(tip.Shape, 4))
        check(close(panel.fields["Diameter"].value_mm(), 8), f"Resize Face on a {kind} starts from the size it has",
              panel.fields["Diameter"].value_mm())
        panel.fields["Diameter"].set_value_mm(5)
        panel._poll(force=True)
        f = panel.feature()
        hole = next(f"Face{i}" for i, x in enumerate(f.Shape.Faces, 1) if type(x.Surface).__name__ == "Cylinder"
                    and abs(x.Surface.Radius - 3) < 1e-6 and x.BoundBox.XMax < 39)
        pick(doc, top if kind == "body" else f, f, hole)
        pump()
        want = VOLUME + (25 - 2 * 6.25) * math.pi * 20
        check(len(panel.picks["faces"]) == 2 and panel.error is None and close(f.Shape.Volume, want),
              f"a second hole picked on the preview, on a {kind}", (panel.picks, panel.error, f.Shape.Volume, want,
                                                                   panel.refused))
        made = round_face(f.Shape, 2.5)
        pick(doc, top if kind == "body" else f, f, made)
        check(len(panel.picks["faces"]) == 2 and panel.refused["faces"], "a face the preview made is refused, with why",
              panel.refused)
        block = panel.blocks["faces"]
        block.items_list.setCurrentRow(1)
        block.remove_items()
        pump()
        check(len(panel.picks["faces"]) == 1, "an item is taken out again from the dialog's list", panel.picks)
        panel.preview.setChecked(False)
        pump()
        check(tip.ViewObject.Visibility and not f.ViewObject.Visibility, "Preview off shows the part as it was",
              (tip.ViewObject.Visibility, f.ViewObject.Visibility))
        panel.reset()
        check(not panel.picks["faces"] and panel.preview.isChecked(), "Reset empties the dialog", panel.picks)
        panel.cancel()
        pump()
        check(shows(tip) and tip.ViewObject.Visibility, "Cancel shows the part again")
        App.closeDocument(doc.Name)
    # the same in a dialog over FreeCAD's own feature
    doc, top, tip = part("body")
    Gui.runCommand("NXStyle_EdgeBlend")
    pump()
    panel = feature_ui.current()
    pick(doc, top, tip, edge(tip.Shape, x=0, y=0))
    panel.radius.set_value_mm(1)
    panel._poll(force=True)
    f = panel.feature()
    pick(doc, top, f, edge(f.Shape, x=40, y=0))
    pump()
    want = VOLUME - 2 * Q * 20
    check(len(panel.picks["edges"]) == 2 and panel.error is None and close(top.Shape.Volume, want),
          "Edge Blend: a second edge picked on the preview", (panel.picks, panel.error, top.Shape.Volume, want))
    panel.cancel()
    pump()
    App.closeDocument(doc.Name)


def in_the_timeline():
    """An edit in the middle of the Body, a deleted feature, files saved and reopened."""
    from nxstyle import direct_feature as df, feature_ui
    doc, top, tip = part("body")
    pull = df.create(df.PullFace, doc, top, [flat(tip.Shape, z=20)], Distance=5)
    fil = top.newObject("PartDesign::Fillet", "Later")
    fil.Base, fil.Radius = (pull, [edge(pull.Shape, x=0, y=0)]), 2
    doc.recompute()
    pull.ViewObject.Visibility = False
    fil.ViewObject.Visibility = True
    pump()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, top.Name, "PullFace.")
    check(Gui.Command.get("NXStyle_EditParameters").isActive(), "Edit Parameters takes it")
    Gui.runCommand("NXStyle_EditParameters")
    pump()
    panel = feature_ui.current()
    check(panel is not None and panel.edit and panel.NAME == "Pull Face", "and opens its dialog")
    if panel is not None:
        panel.fields["Distance"].set_value_mm(10)
        panel._poll(force=True)
        panel.accept()
        Gui.Control.closeDialog()
        pump()
    area = VOLUME / 20 - 4 * Q
    check(close(top.Shape.Volume, area * 30) and fil.ViewObject.Visibility and not pull.ViewObject.Visibility
          and shows(fil), "an edit in the middle rebuilds the part, which stays on show",
          (top.Shape.Volume, area * 30, fil.ViewObject.Visibility))
    path = os.path.join(tempfile.mkdtemp(), "saved.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path)
    pump()
    top, fil, pull = doc.getObject("Body"), doc.getObject("Later"), doc.getObject("PullFace")
    check(shows(fil) and df.is_direct(pull) and pull.ViewObject.Proxy is not None, "saved and reopened it is drawn")
    # Delete, as the tree does it
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, top.Name, "Later.")
    Gui.runCommand("Std_Delete")
    pump()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, top.Name, "PullFace.")
    Gui.runCommand("Std_Delete")
    pump()
    doc.recompute()
    tip = doc.getObject("Round")
    check(doc.getObject("PullFace") is None and top.Tip is tip and close(top.Shape.Volume, VOLUME)
          and tip.ViewObject.Visibility, "deleted, the Body is what it was",
          (top.Tip and top.Tip.Name, top.Shape.Volume, tip.ViewObject.Visibility, modal))
    App.closeDocument(doc.Name)

    old = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "features-0.2.0.FCStd")
    copy = os.path.join(tempfile.mkdtemp(), "old.FCStd")
    with open(old, "rb") as src, open(copy, "wb") as dst:
        dst.write(src.read())
    doc = App.openDocument(copy)
    doc.recompute()
    pump()
    mine = [o for o in doc.Objects if df.is_direct(o)]
    for o in mine:
        o.ViewObject.Visibility = True
    pump()
    unseen = [o.Name for o in mine if drawn(o) is None]
    check(len(mine) == 15 and not unseen, "the features of a 0.2.0 file are drawn now", (len(mine), unseen))
    App.closeDocument(doc.Name)


def clicked():
    """Once with the mouse itself: what the selection observer gets is what a click in the view gives."""
    from nxstyle import feature_ui
    doc, top, tip = part("body")
    view = Gui.getDocument(doc.Name).ActiveView
    view.viewTop()
    view.fitAll()
    pump(0.3)
    Gui.Selection.clearSelection()
    Gui.runCommand("NXStyle_PullFace")
    pump(0.2)
    viewer = view.graphicsView().viewport()
    x, y = view.getPointOnViewport(V(5, 26, 20))
    ratio = viewer.devicePixelRatioF()
    at = QtCore.QPointF(x / ratio, viewer.height() - 1 - y / ratio)
    glob = QtCore.QPointF(viewer.mapToGlobal(at.toPoint()))
    B = QtCore.Qt
    for kind, which, held in ((QtCore.QEvent.MouseMove, B.NoButton, B.NoButton),
                              (QtCore.QEvent.MouseButtonPress, B.LeftButton, B.LeftButton),
                              (QtCore.QEvent.MouseButtonRelease, B.LeftButton, B.NoButton)):
        QtWidgets.QApplication.sendEvent(viewer, QtGui.QMouseEvent(kind, at, glob, which, held, B.NoModifier))
        pump(0.15)
    pump(0.3)
    panel = feature_ui.current()
    check(panel is not None and len(panel.picks["faces"]) == 1 and panel.error is None and shows(panel.feature()),
          "a mouse click on the top face previews the pull", panel and (panel.picks, panel.refused, panel.error))
    if panel is not None:
        panel.cancel()
    pump()
    App.closeDocument(doc.Name)


def main():
    timer = QtCore.QTimer()
    timer.timeout.connect(close_modal)
    timer.start(100)
    window = Gui.getMainWindow()                          # a small window: this machine draws it without a graphics card
    window.showNormal()
    window.resize(1000, 700)
    jobs = [(f"{n} {k}", lambda n=n, k=k: one_command(n, k)) for k in ("body", "solid")
            for n, case in CASES.items() if case]
    jobs += [(f"coaxial {k}", lambda k=k: make_coaxial(k)) for k in ("body", "solid")]
    jobs += [(f.__name__, f) for f in (curves_and_sheets, tube_types, picks_on_the_preview, in_the_timeline, clicked)]
    only = os.environ.get("NXSTYLE_ONLY", "")
    for name, job in jobs:
        if only and only not in name:
            continue
        began = time.monotonic()
        try:
            job()
        except Exception:
            check(False, f"{name} ran to the end", traceback.format_exc())
        finally:
            from nxstyle import feature_ui
            if feature_ui.current() is not None:
                feature_ui.current().cancel()
            if Gui.Control.activeDialog():
                Gui.Control.closeDialog()
            pump(0.01)
            keep = {d.Name for d, _top, _tip in shared.values() if d.Name in App.listDocuments()} if name.startswith("NXStyle") and not failures else ()
            for d in list(App.listDocuments()):
                if d not in keep:
                    App.closeDocument(d)
            if os.environ.get("NXSTYLE_TIMES"):
                print(f"{time.monotonic() - began:6.1f} s  {name}", flush=True)
    check(not modal, "nothing opened a blocking dialog", modal)


try:
    main()
except Exception:
    check(False, "ran to the end", traceback.format_exc())
print(f"{passed} passed, {len(failures)} failed", flush=True)
sys.exit(1 if failures else 0)
