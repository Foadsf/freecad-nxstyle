# SPDX-License-Identifier: LGPL-2.1-or-later
"""Take the pictures of the user interface for the documentation, in the real window, with the example parts:

    python launch_nx.py --run tools/ui_pictures.py --env NXSTYLE_OUT=folder
    python launch_nx.py --run tools/ui_pictures.py --env NXSTYLE_OUT=folder --nxt     # the pictures of FreeCAD-Nxt
    python tools/pictures.py folder

The tutorials' pictures come from their replay; these are the ones no tutorial takes."""

import os
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui

from nxstyle import pictures, samples, shell, showhide
from nxstyle.qt import Qt, QtCore, QtWidgets, mouse_event
from nxstyle.tutorial import qtest

OUT = os.environ.get("NXSTYLE_OUT") or os.getcwd()
failures = []


def wait(ms=600):
    qtest().qWait(ms)


def path(name):
    os.makedirs(OUT, exist_ok=True)
    return os.path.join(OUT, name)


def take(name, widget=None):
    wait(300)
    if not pictures.window(path(name), widget=widget):
        raise RuntimeError(f"{name} was not written")
    print("took", name, flush=True)


def fitted(app="modeling"):
    shell._shell.switch_application(app)
    wait()
    view = Gui.ActiveDocument.ActiveView
    view.viewAxometric() if hasattr(view, "viewAxometric") else view.viewIsometric()
    pictures.aim(view, App.ActiveDocument, "Trimetric", view.getSize(), 0.14)
    wait(300)


def flange():
    body = samples.bearing_flange()
    pictures.pump()
    Gui.Selection.clearSelection()
    return body


def quick_start():
    """The block of "Your first part in five minutes"."""
    doc = App.newDocument("FirstPart")
    b = samples.Builder(doc, "First Part")
    x, y = 40.0, 25.0
    b.feature("Pad", "Extrude", samples.closed((-x, -y), (x, -y), (x, y), (-x, y)), Length=30)
    slot = App.Placement(App.Vector(0, 0, 30), App.Rotation())
    b.feature("Pocket", "Slot", samples.closed((-10, -y), (10, -y), (10, y), (-10, y)), slot, Length=12)
    doc.recompute()
    fitted("modeling")
    take("quick_start.png")
    pictures.part(path("quick_start-part.png"))
    App.closeDocument(doc.Name)


def simulation():
    flange()
    fitted("simulation")
    shell._shell.ribbon.select("Home")
    take("ui_simulation.png")


def applications():
    fitted("modeling")
    ribbon = shell._shell.ribbon
    ribbon.select("Application")
    take("ui_applications.png", ribbon)
    ribbon.select("Home")


def show_and_hide():
    samples.guide_wheel()
    fitted("modeling")
    dialog = showhide.show_dialog()
    take("ui_show_hide.png", dialog)
    dialog.close()


def radial():
    f = shell._shell.navigation.filter_for_active_view()
    p = QtCore.QPoint(40, 40)
    QtWidgets.QApplication.sendEvent(f.widget, mouse_event(QtCore.QEvent.MouseButtonPress, p, Qt.RightButton,
                                                           Qt.RightButton, Qt.NoModifier))
    wait(900)
    menu = f.last_radial
    take("ui_radial.png", menu)
    menu.close()


def nxt_navigator():
    body = flange()
    fitted("modeling")
    doc = App.ActiveDocument
    Gui.Selection.addSelection(doc.Name, body.Name, body.Tip.Name + ".")
    from nxstyle import nxt
    nav = nxt.navigator()
    nav.dep_section.set_open(True)
    nav.det_section.set_open(True)
    nav.refresh()
    wait(900)
    take("nxt_navigator.png")
    Gui.Selection.clearSelection()


def nxt_section():
    from freecad.nxt.tools import section_view
    Gui.runCommand("Nxt_SectionView")
    wait(1200)
    section = section_view.current()
    if section is None:
        raise RuntimeError("no section view")
    take("nxt_section.png")
    section_view.end(section)
    wait(400)


def nxt_handles():
    doc = App.newDocument("Bracket")
    b = samples.Builder(doc, "Bracket")
    pad = b.feature("Pad", "Base", samples.rounded(80, 50, 8), Length=24)
    doc.recompute()
    fitted("modeling")
    Gui.ActiveDocument.setEdit(pad.Name)
    wait(1500)
    view = Gui.ActiveDocument.ActiveView
    pictures.aim(view, doc, "Trimetric", view.getSize(), 0.25)
    wait(600)
    take("nxt_pad_gizmos.png")
    Gui.Control.closeDialog()
    Gui.ActiveDocument.resetEdit()


def main():
    jobs = (nxt_navigator, nxt_section, nxt_handles) if os.environ.get("NXSTYLE_NXT_EXPECTED") else \
        (quick_start, simulation, applications, show_and_hide, radial)
    for job in jobs:
        try:
            job()
        except Exception:
            failures.append(job.__name__)
            traceback.print_exc()
    print(f"{len(jobs) - len(failures)} of {len(jobs)} jobs done; failed: {failures or 'none'}", flush=True)


main()
sys.stdout.flush()
sys.exit(1 if failures else 0)