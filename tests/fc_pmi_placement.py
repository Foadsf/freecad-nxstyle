# SPDX-License-Identifier: LGPL-2.1-or-later
"""Placing PMI labels survives the label or its document going away (run with freecadcmd; not part of the
unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_pmi_placement.py

A label deleted while it was being placed made Esc raise, the session stayed, and every later placement
failed on cancelling it. And the mouse: FreeCAD hands a view callback the scene's event node, not the event, so real
Coin events go through such a node here, in an oblique and a perspective view. Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import pmi_ui  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def attempt(what, call):
    try:
        call()
        check(True, what)
    except Exception as e:
        check(False, what, f"{type(e).__name__}: {e}")


def note(doc, plate):
    obj = pmi_ui.create("Note", [(plate, "Face6")], doc, Text=["N"])
    doc.recompute()
    return obj


class SceneView:
    """What PlacementSession asks of a 3D view, over a real Coin camera and event node (no window)."""
    SIZE = 800, 600

    def __init__(self, perspective):
        from pivy import coin
        self.coin, self.kind = coin, "Perspective" if perspective else "Orthographic"
        self.root = coin.SoType.fromName("SoFCUnifiedSelection").createInstance()     # as in FreeCAD's own view
        self.root.ref()
        self.camera = coin.SoPerspectiveCamera() if perspective else coin.SoOrthographicCamera()
        self.camera.position.setValue(120, -150, 110)
        self.camera.pointAt(coin.SbVec3f(5, 5, 5), coin.SbVec3f(0, 0, 1))
        self.camera.focalDistance.setValue(200)
        self.camera.nearDistance.setValue(1)
        self.camera.farDistance.setValue(1000)
        if not perspective:
            self.camera.height.setValue(90)
        self.node = coin.SoEventCallback()
        self.root.addChild(self.camera)
        self.root.addChild(self.node)
        self.region = coin.SbViewportRegion(*self.SIZE)
        self.callbacks = []

    def addEventCallbackPivy(self, kind, callback):
        entry = kind, callback, lambda _data, node: callback(node)      # FreeCAD passes the node alone
        self.callbacks.append(entry)
        self.node.addEventCallback(kind, entry[2], None)
        return callback

    def removeEventCallbackPivy(self, kind, callback):
        self.callbacks = [c for c in self.callbacks if c[1] is not callback]

    def getSceneGraph(self):
        return self.root

    def selects(self):
        return bool(self.root.getField("selectionEnabled").getValue())

    def getCameraType(self):
        return self.kind

    def getCameraNode(self):
        return self.camera

    def getViewDirection(self):
        return App.Vector(*self.camera.orientation.getValue().multVec(self.coin.SbVec3f(0, 0, -1)).getValue())

    def volume(self):
        return self.camera.getViewVolume(self.SIZE[0] / self.SIZE[1])

    def getPoint(self, x, y):
        return App.Vector(*self.volume().getPlanePoint(self.camera.focalDistance.getValue(), self.coin.SbVec2f(
            x / self.SIZE[0], y / self.SIZE[1])).getValue())

    def pixel(self, point):
        out = self.volume().projectToScreen(self.coin.SbVec3f(*point))
        return out[0] * self.SIZE[0], out[1] * self.SIZE[1]

    def send(self, event, x, y, down=None):
        """The event through the scene; was it taken?"""
        event.setPosition(self.coin.SbVec2s(x, y))
        if down is not None:
            event.setState(self.coin.SoButtonEvent.DOWN if down else self.coin.SoButtonEvent.UP)
        live, action = list(self.callbacks), self.coin.SoHandleEventAction(self.region)
        action.setEvent(event)
        if live:
            action.apply(self.root)
        return bool(action.isHandled())

    def button(self, x, y, down):
        event = self.coin.SoMouseButtonEvent()
        event.setButton(self.coin.SoMouseButtonEvent.BUTTON1)
        return self.send(event, x, y, down)

    def key(self, key):
        event = self.coin.SoKeyboardEvent()
        event.setKey(key)
        return self.send(event, 10, 10, True)


def mouse_places_the_label():
    for perspective in (False, True):
        view = SceneView(perspective)
        doc = App.newDocument("Mouse")
        doc.UndoMode = 1
        plate = doc.addObject("Part::Box", "Plate")
        doc.recompute()
        label = note(doc, plate)
        before = App.Vector(label.LabelOffset)
        session = pmi_ui.PlacementSession(label, view)
        # install() works only with FreeCAD's window; the callbacks are the ones it registers
        with mock.patch.object(pmi_ui.App, "GuiUp", 1):
            installed = session.install()
        selecting = [view.selects()]
        taken = [view.button(300, 200, True)]
        taken.append(view.send(view.coin.SoLocation2Event(), 420, 330))
        taken.append(view.button(500, 380, False))
        selecting.append(view.selects())
        x, y = view.pixel(label.Anchor + label.LabelOffset)
        check(installed and taken == [False] * 3 and session.done and abs(x - 500) < 0.6 and abs(y - 380) < 0.6,
              f"{view.kind}: press, drag and release put the label under the pointer",
              f"installed {installed}, taken {taken}, label at {x:.1f}, {y:.1f} (pointer 500, 380), "
              f"moved {(label.LabelOffset - before).Length:.1f} mm")
        # over anything it can select, the label included, FreeCAD's selection would keep the release to itself
        check(selecting == [False, True], f"{view.kind}: the selection waits for the placement", selecting)
        placed = App.Vector(label.LabelOffset)
        session = pmi_ui.PlacementSession(label, view)
        with mock.patch.object(pmi_ui.App, "GuiUp", 1):
            session.install()
        view.button(200, 200, True)
        esc = view.key(view.coin.SoKeyboardEvent.ESCAPE)
        check(session.done and view.selects() and (label.LabelOffset - placed).Length < 1e-9,
              f"{view.kind}: Esc while dragging puts the label back", f"taken {esc}, {placed} -> {label.LabelOffset}")
        session = pmi_ui.PlacementSession(label, view)
        with mock.patch.object(pmi_ui.App, "GuiUp", 1):
            session.install()
        view.send(view.coin.SoLocation2Event(), 250, 250)
        waiting = not session.done
        with mock.patch.object(pmi_ui.Gui, "Control", mock.Mock(activeDialog=lambda: True)):
            view.send(view.coin.SoLocation2Event(), 260, 250)
        check(waiting and session.done and view.selects() and (label.LabelOffset - placed).Length < 1e-9,
              f"{view.kind}: a dialog opened before the click gets the click", (waiting, session.done, view.selects()))
        App.closeDocument(doc.Name)


def main():
    import FreeCADGui
    FreeCADGui.setupWithoutGUI()                    # registers the node types of FreeCAD's 3D view
    with mock.patch.object(FreeCADGui, "Control", mock.Mock(activeDialog=lambda: False), create=True):
        mouse_places_the_label()
    for dragging in (False, True):
        state = "dragging" if dragging else "before the click"
        doc = App.newDocument("Place")
        doc.UndoMode = 1
        plate = doc.addObject("Part::Box", "Plate")
        doc.recompute()
        first, second = note(doc, plate), note(doc, plate)
        session = pmi_ui.start_placement(first)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        doc.removeObject(first.Name)
        attempt(f"deleted {state}: the next placement starts", lambda: pmi_ui.start_placement(second))
        check(pmi_ui.placement["session"] is not session, f"deleted {state}: the old session is gone")
        check(not doc.HasPendingTransaction, f"deleted {state}: no transaction is left open")
        pmi_ui.placement["session"] = None

        third = note(doc, plate)
        session = pmi_ui.start_placement(third)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        doc.removeObject(third.Name)
        attempt(f"deleted {state}: the release that follows is quiet",
                lambda: session.release(App.Vector(6, 6, 30)))
        pmi_ui.placement["session"] = None

        session = pmi_ui.start_placement(second)
        if dragging:
            session.press(App.Vector(5, 5, 30))
        App.closeDocument(doc.Name)
        attempt(f"document closed {state}: Esc is quiet", session.cancel)
        check(pmi_ui.placement["session"] is None, f"document closed {state}: the session is gone")
        pmi_ui.placement["session"] = None


try:
    main()
except Exception:
    check(False, "the test ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
