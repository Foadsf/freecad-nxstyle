# SPDX-License-Identifier: LGPL-2.1-or-later
"""Self-test helper: run a command that opens a modal dialog and answer it from inside the dialog's own loop."""

import traceback

from .qt import QtCore, QtWidgets


def button(dialog, which):
    for box in dialog.findChildren(QtWidgets.QDialogButtonBox):
        found = box.button(which)
        if found is not None:
            return found
    return None


def answering(smoke, run, act, shot=None, timeout_ms=6000):
    """Call run(); when a modal dialog opens, screenshot it, call act(dialog), and close it if act did not.
    Returns {"title", "result", "error"}; "title" is missing when no dialog opened."""
    seen = {}
    left = [timeout_ms // 100]

    def poll():
        if seen.get("done"):
            return
        dialog = QtWidgets.QApplication.activeModalWidget()
        if dialog is None:
            left[0] -= 1
            if left[0] > 0:
                QtCore.QTimer.singleShot(100, poll)
            return
        seen["done"] = True
        seen["title"] = dialog.windowTitle()
        try:
            if shot:
                smoke.shot(shot, dialog)
            seen["result"] = act(dialog)
        except Exception:
            seen["error"] = traceback.format_exc()
        if dialog.isVisible():
            dialog.reject()

    QtCore.QTimer.singleShot(100, poll)
    run()
    QtWidgets.QApplication.processEvents()
    seen["done"] = True          # a dialog that never came must not be answered later
    return seen
