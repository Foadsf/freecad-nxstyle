# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX, Parasolid and JT files in the real window: File > Open, a file dropped on the window, the NX-Style commands,
the colours on the screen and the Information window.

    python launch_nx.py --run tests/fc_exchange_window.py
"""

import os
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import FreeCAD as App  # noqa: E402
import FreeCADGui as Gui  # noqa: E402
from PySide import QtCore, QtGui, QtWidgets  # noqa: E402

import exchange_bytes as made  # noqa: E402

REAL = os.path.join(HERE, "data", "nx")
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
failures = []
passed = 0
SHADES = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 0.0), (0.0, 1.0, 1.0), (1.0, 0.0, 1.0)]


def check(ok, what, detail=""):
    global passed
    if ok:
        passed += 1
        print(f"ok   {what}", flush=True)
    else:
        failures.append(what)
        print(f"FAIL {what}  -- {detail}", flush=True)


def pump(seconds=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 20)


def write(name, data):
    path = os.path.join(OUT, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def bodies(doc):
    return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]


def information():
    return [w for w in QtWidgets.QApplication.topLevelWidgets() if w.objectName() == "NXInformation" and w.isVisible()]


def close_information():
    for w in information():
        w.close()
    pump()


def file_open():
    """Gui.open is what File > Open does with the name that its dialog gives."""
    for name in ("hub.prt", "bottle.x_t"):
        close_information()
        Gui.open(os.path.join(REAL, name))
        pump()
        doc = App.ActiveDocument
        check(doc is not None and len(bodies(doc)) == 1 and bodies(doc)[0].Shape.isValid(), f"File > Open: {name}")
        check(not information(), f"{name}: nothing to report, so no window", [w.windowTitle() for w in information()])
        App.closeDocument(doc.Name)


def dropped():
    path = write("dropped.jt", made.jt_block("9.5", (10.0, 20.0, 30.0), made.xt_binary(made.block_records((10, 20, 30)))))
    data = QtCore.QMimeData()
    data.setUrls([QtCore.QUrl.fromLocalFile(path)])
    window = Gui.getMainWindow()
    before = set(App.listDocuments())
    event = QtGui.QDropEvent(QtCore.QPointF(300, 300), QtCore.Qt.CopyAction, data, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(window, event)
    pump(1.0)
    new = [App.getDocument(n) for n in App.listDocuments() if n not in before]
    check(len(new) == 1 and len(bodies(new[0])) == 1 and abs(bodies(new[0])[0].Shape.Volume - 6000) < 1e-6,
          "a file dropped on the window opens", [d.Name for d in new])


def colours():
    from nxstyle import nx_prt_import
    doc = nx_prt_import.open(write("colour.x_t", made.xt_text(made.block_records((20, 20, 20), colors=SHADES))))
    pump()
    view = Gui.ActiveDocument.ActiveView
    view.setAnimationEnabled(False)
    body = bodies(doc)[0]
    check(body.ViewObject.Visibility, "the Body is shown")
    for call, side in (("viewFront", 2), ("viewRear", 3), ("viewLeft", 0), ("viewRight", 1), ("viewTop", 5), ("viewBottom", 4)):
        getattr(view, call)()
        view.fitAll()
        pump()
        picture = os.path.join(OUT, f"{call}.png")
        view.saveImage(picture, 200, 200, "White")
        pixel = QtGui.QImage(picture).pixelColor(100, 100)
        got = (pixel.redF(), pixel.greenF(), pixel.blueF())
        want = SHADES[side]
        light = max(got)
        check(light > 0.3 and all((g > 0.6 * light) == (w > 0.5) for g, w in zip(got, want)), f"{call}: the colour of that side",
              (got, want))


def commands():
    """The dialogs answer with a file; the rest runs as it does for the user."""
    from nxstyle import nx_prt_ui
    dialog = nx_prt_ui.QtWidgets.QFileDialog
    boxes, answers = [], []
    was = dialog.getOpenFileName, nx_prt_ui.QtWidgets.QMessageBox.warning
    dialog.getOpenFileName = staticmethod(lambda *a, **k: (answers.pop(0), ""))
    nx_prt_ui.QtWidgets.QMessageBox.warning = staticmethod(lambda parent, title, text, *a: boxes.append(text))
    try:
        doc = App.newDocument("Mine")
        answers.append(os.path.join(REAL, "mtc-one-part.jt"))
        Gui.runCommand("NXStyle_ImportNXPart")
        pump(1.0)
        check(len(bodies(doc)) == 1 and App.ActiveDocument.Name == doc.Name, "Import puts the file into the open document")
        shown = information()
        text = shown[0].findChild(QtWidgets.QPlainTextEdit).toPlainText() if shown else ""
        check("INCOMPLETE" in text and "Not read:" in text and "HEX NUT" in text, "the Information window lists what is missing", text[:300])
        check(any("(incomplete)" in o.Label for o in doc.Objects), "and the navigator shows it as incomplete")
        close_information()
        answers.append(os.path.join(REAL, "hub.prt"))
        count = len(App.listDocuments())
        Gui.runCommand("NXStyle_InspectNXPart")
        pump()
        shown = information()
        text = shown[0].findChild(QtWidgets.QPlainTextEdit).toPlainText() if shown else ""
        check("23 faces, exact" in text and len(App.listDocuments()) == count, "Inspect lists the file without opening it", text[:300])
        close_information()
        answers.append(write("creo.prt", b"#UGC:2 PART 1\n"))
        Gui.runCommand("NXStyle_ImportNXPart")
        pump()
        check(len(boxes) == 1 and "Creo" in boxes[0], "a Creo part is refused in a message", boxes)
        check(QtWidgets.QApplication.overrideCursor() is None, "the wait cursor is gone")
        answers.append(write("machine.jt", made.jt_assembly("10.5")))
        Gui.runCommand("NXStyle_OpenCADFile")
        pump(1.0)
        links = [o for o in App.ActiveDocument.Objects if o.TypeId == "App::Link"]
        check(len(links) == 3 and all(o.ViewObject.Visibility for o in links), "Open STEP, NX or JT opens an assembly", len(links))
        view = Gui.ActiveDocument.ActiveView
        view.setAnimationEnabled(False)
        view.viewIsometric()
        view.fitAll()
        pump()
        view.saveImage(os.path.join(OUT, "assembly.png"), 600, 400, "White")
        box = App.ActiveDocument.RootObjects[0].ViewObject.getBoundingBox()
        check(abs(box.XMax - 264.0) < 0.5 and abs(box.ZMax - (152.4 + 76.2)) < 0.5, "its components are where they should be", str(box))
    finally:
        dialog.getOpenFileName, nx_prt_ui.QtWidgets.QMessageBox.warning = staticmethod(was[0]), staticmethod(was[1])


def main():
    for part in (file_open, dropped, colours, commands):
        try:
            part()
        except Exception:
            traceback.print_exc()
            failures.append(part.__name__)
        close_information()
        for name in list(App.listDocuments()):
            App.closeDocument(name)
        pump()
    print(f"{passed} passed, {len(failures)} failed: {failures}", flush=True)
    return 1 if failures else 0


try:
    code = main()
except Exception:
    traceback.print_exc()
    code = 1
sys.exit(code)
