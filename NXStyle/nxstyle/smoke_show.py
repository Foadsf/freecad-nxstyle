# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test of NX's Show (Ctrl+Shift+K) and its neighbours, called from smoke.py, through the real keys on a part
whose sketch FreeCAD hid after a Pad (tutorial AX's case) and a second, hidden body:

- the hidden sketch selected (by name, then through its Body), Ctrl+Shift+K at once: shown;
- the hidden body clicked in the Part Navigator, Ctrl+Shift+K at once with the focus still there: shown;
- nothing selected, Ctrl+Shift+K: the Show dialog lists the hidden objects; OK shows the picked one, one undo step;
- Ctrl+B at once after a pick hides it; Ctrl+Shift+U shows all; Ctrl+Shift+B inverts;
- keys whose command needs a selection, at once after the pick: Ctrl+I (Object Information), Ctrl+D (Delete, an
  alias action) - shortcuts.KeyGate and enable_if_active.

"At once" is before FreeCAD's command-state timer has seen the selection: each case first waits for that timer to
grey Std_ShowSelection for the empty selection and records that it was still greyed at the key, else the check
does not reach the race (AX's miss: NX-Style's Show action was greyed the same way, and Qt dropped the key).

Two of FreeCAD's timers decide whether a click in the Part Navigator gets there (FreeCAD 1.1.4, measured):

- its tree follows a selection change 100 ms later, and a click before that is lost: the tree first catches up with
  the (empty) selection and drops the item just clicked. A user is never that fast after a clear, a script is, so
  stale_wait waits for the tree too;
- the command states follow within 150 ms. The timer may run already, so any event processed between the click and
  the key can enable the action. The click selects at once: read the selection and press the key without waiting."""

import traceback

import FreeCAD as App
import FreeCADGui as Gui

from . import navigator_status, showhide
from .qt import QtCore, QtWidgets, Qt
from .smoke_selection import qwait


def tree_pending(tree=None):
    """Whether FreeCAD's tree still has to catch up with a change (one of its timers runs): a click is lost then."""
    tree = tree or navigator_status.model_tree()
    return tree is not None and any(t.isActive() for t in tree.findChildren(QtCore.QTimer))


def stale_wait():
    """Clear the selection and wait until FreeCAD has taken note: Std_ShowSelection greyed, the tree caught up."""
    Gui.Selection.clearSelection()
    acts = Gui.Command.get("Std_ShowSelection").getAction() or []
    for _ in range(80):
        if acts and not any(a.isEnabled() for a in acts) and not tree_pending():
            return
        qwait(50)


def actions_enabled(name):
    return [a.isEnabled() for a in Gui.Command.get(name).getAction() or []]


def freecad_show_enabled():
    """Whether FreeCAD's own Show Selection action is enabled now (False just after a pick: the race is reached)."""
    return actions_enabled("Std_ShowSelection")


def key_on(widget, seq):
    from .smoke import decode
    from .tutorial import qtest
    app = QtWidgets.QApplication.instance()
    if app.activeWindow() is None and hasattr(app, "setActiveWindow"):
        app.setActiveWindow(Gui.getMainWindow())
    widget.setFocus()
    k, m = decode(seq)
    qtest().keyClick(widget, k, m)
    QtWidgets.QApplication.processEvents()


def click_tree(tree, doc, name):
    """Click the Part Navigator item of object `name` in document `doc` (column 2 holds the internal name), as a
    user does; None when there is no such item. The item is used at once: FreeCAD rebuilds its tree items. No event
    is processed after the click, so that a key can follow it before FreeCAD's timers run."""
    from .tutorial import qtest
    it = QtWidgets.QTreeWidgetItemIterator(tree)
    in_doc = False                  # the walk is depth first: an item belongs to the last document item before it
    while it.value():
        v = it.value()
        if tree.indexOfTopLevelItem(v) >= 0:
            in_doc = v.text(0) == doc.Label
        elif in_doc and tree.columnCount() > 2 and v.text(2) == name:
            tree.scrollToItem(v)
            rect = tree.visualItemRect(v)
            center = rect.center()
            at = tree.itemAt(center)
            seen = {"hidden": v.isHidden(), "rect": (rect.x(), rect.y(), rect.width(), rect.height()),
                    "at": at.text(2) if at is not None else None, "tree still catching up": tree_pending(tree)}
            qtest().mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, center)
            return seen
        it += 1
    return None


def build(doc):
    import Part
    body = doc.addObject("PartDesign::Body", "Body")
    sk = body.newObject("Sketcher::SketchObject", "Sketch")
    sk.AttachmentSupport = [(body.Origin.OriginFeatures[3], "")]
    sk.MapMode = "FlatFace"
    p = [App.Vector(0, 0, 0), App.Vector(30, 0, 0), App.Vector(30, 20, 0), App.Vector(0, 20, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(p[i], p[(i + 1) % 4]), False)
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = 10
    other = doc.addObject("PartDesign::Body", "Body001")
    other.Label = "Second Body"
    box = other.newObject("PartDesign::AdditiveBox", "Box")
    box.Placement.Base = App.Vector(50, 0, 0)
    doc.recompute()
    sk.ViewObject.Visibility = False        # what FreeCAD's Pad command does to its sketch
    other.ViewObject.Visibility = False
    return body, sk, other


def run(smoke):
    before = App.ActiveDocument
    doc = App.newDocument("SmokeShow")
    doc.UndoMode = 1
    try:
        body, sk, other = build(doc)
        Gui.getDocument(doc.Name).ActiveView.setActiveObject("pdbody", body)
        qwait(300)

        # 1. the hidden sketch selected as tutorial AX does, by name and through its Body; the key in the 3D view
        got = {}
        for how, sub in (("by name", None), ("through its Body", f"{sk.Name}.")):
            sk.ViewObject.Visibility = False
            stale_wait()
            if sub is None:
                Gui.Selection.addSelection(doc.Name, sk.Name)
            else:
                Gui.Selection.addSelection(doc.Name, body.Name, sub)
            stale = freecad_show_enabled()
            smoke.press("Ctrl+Shift+K")
            QtWidgets.QApplication.processEvents()
            got[how] = {"shown": sk.ViewObject.Visibility, "Std_ShowSelection enabled at the key": stale}
        smoke.check("Show (Ctrl+Shift+K) right after selecting a hidden sketch shows it, by name and through its "
                    "Body (tutorial AX)", all(g["shown"] and g["Std_ShowSelection enabled at the key"] == [False]
                                              for g in got.values()),
                    f"{got} (the action must still be greyed at the key, [False], else this does not reach the race)")

        # 2. the hidden body clicked in the Part Navigator; the key with the focus still in the navigator. Start from
        # NX's default filters, as a new part does (the detail records what an earlier step left)
        sh = smoke.shell
        filters = (sh.type_filter.currentText(), getattr(sh.scope_filter, "currentText", lambda: "?")())
        sh.type_filter.setCurrentIndex(0)
        sh.scope_filter.select("assembly")
        sh.show_part_navigator()
        tree = navigator_status.model_tree()
        stale_wait()
        item = click_tree(tree, doc, other.Name) if tree is not None else None
        picked, stale = None, None
        if item:
            picked = sorted(s.ObjectName for s in Gui.Selection.getSelectionEx("", 0))
            stale = freecad_show_enabled()
            key_on(tree, "Ctrl+Shift+K")
        smoke.check("Show (Ctrl+Shift+K) right after picking a hidden body in the Part Navigator shows it",
                    item and picked == [other.Name] and other.ViewObject.Visibility and stale == [False],
                    f"tree item clicked {item}; selected {picked}; Std_ShowSelection enabled at the key {stale}; "
                    f"shown {other.ViewObject.Visibility}; filters before the reset (type, scope) {filters}")

        # 3. nothing selected: the dialog lists the hidden objects; OK shows the picked one, one undo step
        if showhide._show is not None:         # a dialog left from a failed case would keep the main window inactive
            showhide._show.close()
        sk.ViewObject.Visibility = False
        other.ViewObject.Visibility = False
        stale_wait()
        smoke.press("Ctrl+Shift+K")
        qwait(200)
        dlg = showhide._show
        listed, shown, after_undo = None, None, None
        if dlg is not None and dlg.isVisible():
            listed = [dlg.list.item(i).data(Qt.UserRole) for i in range(dlg.list.count())]
            target = next(dlg.list.item(i) for i in range(dlg.list.count())
                          if dlg.list.item(i).data(Qt.UserRole) == other.Name)
            target.setSelected(True)
            smoke.shot("show_dialog.png", dlg)
            dlg.ok.click()
            QtWidgets.QApplication.processEvents()
            shown = (other.ViewObject.Visibility, sk.ViewObject.Visibility)
            names = doc.UndoNames[:1]
            doc.undo()
            after_undo = (other.ViewObject.Visibility, names)
        smoke.check("Show (Ctrl+Shift+K) with nothing selected lists the hidden objects; OK shows the picked one, "
                    "as one undo step", listed == [other.Name, sk.Name] and shown == (True, False)
                    and after_undo == (False, ["Show"]) and not dlg.isVisible(),
                    f"dialog open {dlg is not None}; listed {listed}; (body, sketch) shown after OK {shown}; "
                    f"after undo (body shown, undo names) {after_undo}")

        # 4. Hide at once after a pick, Show All, Invert: still on their keys
        other.ViewObject.Visibility = True
        stale_wait()
        Gui.Selection.addSelection(doc.Name, other.Name)
        smoke.press("Ctrl+B")
        hidden = not other.ViewObject.Visibility
        stale_wait()
        smoke.press("Ctrl+Shift+U")
        qwait(100)
        all_shown = sk.ViewObject.Visibility and other.ViewObject.Visibility and body.ViewObject.Visibility
        smoke.press("Ctrl+Shift+B")
        inverted = not (other.ViewObject.Visibility or body.ViewObject.Visibility)
        smoke.press("Ctrl+Shift+B")
        back = other.ViewObject.Visibility and body.ViewObject.Visibility
        smoke.check("Hide (Ctrl+B) right after a pick, Show All (Ctrl+Shift+U) and Invert (Ctrl+Shift+B) by their "
                    "keys", hidden and all_shown and inverted and back,
                    f"hidden by Ctrl+B {hidden}; all shown by Ctrl+Shift+U {all_shown}; inverted {inverted}; "
                    f"inverted back {back}")

        # 5. any NX key whose command needs a selection, right after the pick: Object Information (Ctrl+I, the
        # command's own action) and Delete (Ctrl+D, an alias that triggers Std_Delete)
        lone = doc.addObject("Part::Box", "Lone")
        doc.recompute()
        stale_wait()
        Gui.Selection.addSelection(doc.Name, other.Name)
        info_stale = actions_enabled("NXStyle_ObjectInfo")
        smoke.press("Ctrl+I")
        qwait(100)
        win = next((w for w in QtWidgets.QApplication.topLevelWidgets()
                    if w.objectName() == "NXInformation" and w.isVisible()), None)
        edit = win.findChild(QtWidgets.QPlainTextEdit) if win is not None else None
        info = edit is not None and f"({other.Name})" in edit.toPlainText()
        if win is not None:
            win.close()
        stale_wait()
        Gui.Selection.addSelection(doc.Name, lone.Name)
        delete_stale = actions_enabled("Std_Delete")
        smoke.press("Ctrl+D")
        QtWidgets.QApplication.processEvents()
        deleted = doc.getObject("Lone") is None
        smoke.check("Object Information (Ctrl+I) and Delete (Ctrl+D) right after a pick, while FreeCAD still greys "
                    "their actions", info and deleted and info_stale == [False] and delete_stale == [False],
                    f"Information window {info}; Lone deleted {deleted}; actions enabled at the key: Object "
                    f"Information {info_stale}, Delete {delete_stale} (must be [False], else this does not reach "
                    f"the race)")
    except Exception:
        smoke.check("show scenario ran", False, traceback.format_exc().splitlines()[-1])
        smoke.info["traceback show"] = traceback.format_exc()
    finally:
        if showhide._show is not None:
            showhide._show.close()
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        if before is not None and before.Name in App.listDocuments():
            App.setActiveDocument(before.Name)
