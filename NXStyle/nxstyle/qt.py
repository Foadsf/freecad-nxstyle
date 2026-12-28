# SPDX-License-Identifier: LGPL-2.1-or-later
"""Qt shims so the same code runs on FreeCAD 1.0 (PySide2) and 1.1+ (PySide6)."""

from PySide import QtCore, QtGui  # FreeCAD's own PySide wrapper

try:
    from PySide import QtWidgets
except ImportError:  # very old wrappers put widgets in QtGui
    QtWidgets = QtGui

QAction = getattr(QtGui, "QAction", None) or QtWidgets.QAction
Qt = QtCore.Qt


def pos(ev):
    """Widget-local mouse position as QPoint (PySide6 deprecates ev.pos())."""
    if hasattr(ev, "position"):
        return ev.position().toPoint()
    return ev.pos()


def global_pos(ev):
    if hasattr(ev, "globalPosition"):
        return ev.globalPosition().toPoint()
    return ev.globalPos()


def exec_menu(menu, at):
    run = getattr(menu, "exec", None) or getattr(menu, "exec_")
    return run(at)


def exec_dialog(dlg):
    run = getattr(dlg, "exec", None) or getattr(dlg, "exec_")
    return run()


def mouse_event(kind, local, button, buttons, modifiers):
    """Build a QMouseEvent that works with both Qt5 and Qt6 constructors."""
    localf = QtCore.QPointF(local)
    try:
        return QtGui.QMouseEvent(kind, localf, localf, button, buttons, modifiers)
    except TypeError:
        return QtGui.QMouseEvent(kind, local, button, buttons, modifiers)


def copy_text(text):
    """Put text on the clipboard; False when another program is holding it."""
    clip = QtWidgets.QApplication.clipboard()
    clip.setText(text)
    return clip.ownsClipboard()


def color(hexstr):
    return QtGui.QColor(hexstr)


def _ancestors(widget):
    w = widget
    while w is not None:
        yield w
        try:
            w = w.parentWidget()
        except (AttributeError, RuntimeError):
            return


def esc_cancels(obj, roots=()):
    """Does Esc on obj mean "cancel the command" (NX), rather than "clear/close this field"?

    Inside the command's own panel (roots), the Tasks dock or a 3D view it does. In a text
    field elsewhere (the Command Finder, a quantity field outside the panel) the field
    keeps the key. Everywhere else (navigator, ribbon, main window) NX's Esc cancels.
    """
    if not isinstance(obj, QtWidgets.QWidget):
        return True
    chain = list(_ancestors(obj))
    for w in chain:
        if any(w is r for r in roots if r is not None):
            return True
        try:
            if w.objectName() == "Tasks" or w.inherits("Gui::View3DInventor"):
                return True
        except RuntimeError:
            continue
    text_types = tuple(t for t in (getattr(QtWidgets, n, None) for n in
                                   ("QLineEdit", "QPlainTextEdit", "QTextEdit")) if t is not None)
    return not isinstance(obj, text_types)


def _alive_button(box, which):
    """box.button(which), or None when Qt has already deleted the box or the button
    (the Tasks dock's first button box is replaced while the shell settles at
    startup; handing back the deleted button crashed the first dialog's _show)."""
    try:
        b = box.button(which)
        if b is not None:
            b.objectName()          # raises RuntimeError on a deleted C++ object
        return b
    except RuntimeError:
        return None


def dialog_button(which, form=None):
    """The OK/Apply/... button of the task dialog that holds form, not another dialog's.

    FreeCAD puts the panel form and its button box under one Tasks-dock child; searching
    that subtree keeps a second dialog's button box (or a stale one) out. Without a form,
    the first visible button box in the Tasks dock wins.
    """
    try:
        import FreeCADGui as Gui
        dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")
    except Exception:
        dock = None
    if form is not None:
        # On FreeCAD 26.3 (PySide6), calling findChildren() on an unwrapped C++ ancestor
        # returned by parentWidget() (Gui::TaskView::TaskPanel) invalidates the returned
        # QPushButton wrapper as soon as that ancestor leaves scope. Querying from the
        # Tasks QDockWidget instead keeps the button wrapper valid, while walking form's
        # ancestors innermost-first preserves the exact per-dialog scoping.
        if dock is not None and dock.isAncestorOf(form):
            ancestors = []
            for w in _ancestors(form):
                if w is dock:
                    break
                ancestors.append(w)
            boxes = dock.findChildren(QtWidgets.QDialogButtonBox)
            for a in ancestors:
                for box in boxes:
                    if a is box or a.isAncestorOf(box):
                        b = _alive_button(box, which)
                        if b is not None:
                            return b
            return None
        # Standalone dialog outside the Tasks dock (e.g. unit tests)
        for w in _ancestors(form):
            if dock is not None and w is dock:
                break
            boxes = w.findChildren(QtWidgets.QDialogButtonBox) if hasattr(w, "findChildren") else []
            for box in boxes:
                b = _alive_button(box, which)
                if b is not None:
                    return b
        return None
    boxes = dock.findChildren(QtWidgets.QDialogButtonBox) if dock is not None else []
    alive = [(box, _alive_button(box, which)) for box in boxes]
    alive = [(box, b) for box, b in alive if b is not None]
    for box, b in sorted(alive, key=lambda pair: not pair[0].isVisible()):
        if b.isVisible() or len(alive) == 1:
            return b
    return None
