# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dialogs that stay open while you work: the model can be turned, selected and changed behind them, as in NX.

show() keeps one window per kind in front of the main window, and closes it with the document it is about.
"""

from .qt import Qt, QtCore, QtWidgets

_open = {}


def current(key):
    return _open.get(key)


def show(key, make, document=None):
    """Bring up the dialog of this kind, made by make(parent) when it is not open yet. document: the name of the
    document it is about: another one's dialog is replaced, and it closes with the document."""
    old = _open.get(key)
    if old is not None:
        if getattr(old, "nx_document", None) == document:
            old.show()
            old.raise_()
            old.activateWindow()
            return old
        old.close()
    dialog = make(_main_window())
    dialog.nx_document = document
    dialog.setAttribute(Qt.WA_DeleteOnClose, True)
    dialog.setModal(False)
    _open[key] = dialog
    dialog.destroyed.connect(lambda *_: _open.pop(key, None) if _open.get(key) is dialog else None)
    if document is not None:
        watch = QtCore.QTimer(dialog)
        watch.setInterval(400)
        watch.timeout.connect(lambda: _close_orphan(dialog))
        watch.start()
    dialog.show()
    return dialog


def _close_orphan(dialog):
    import FreeCAD as App
    if dialog.nx_document not in App.listDocuments():
        dialog.close()


def _main_window():
    try:
        import FreeCADGui as Gui
        window = Gui.getMainWindow()
    except Exception:
        return None
    return window if isinstance(window, QtWidgets.QWidget) else None
