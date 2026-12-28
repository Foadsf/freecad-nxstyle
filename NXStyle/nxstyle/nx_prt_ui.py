# SPDX-License-Identifier: LGPL-2.1-or-later
"""The commands that import and inspect Siemens NX, Parasolid, JT and PLM XML files."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import exchange_read, nx_prt_import
from .qt import QtCore, QtWidgets


def _pattern(extensions) -> str:
    return " ".join("*" + e for e in extensions)


FILE_FILTER = ";;".join(
    [f"NX, Parasolid, JT and PLM XML ({_pattern(exchange_read.EXTENSIONS)})"]
    + [f"{name} ({_pattern(group)})" for name, group in exchange_read.FILTERS] + ["All files (*)"])


def _run(title: str, work):
    """Let the user pick a file and do ``work`` with it; a refusal is told in a message box."""
    parent = Gui.getMainWindow()
    path, _ = QtWidgets.QFileDialog.getOpenFileName(parent, title, "", FILE_FILTER)
    if not path:
        return None
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    message = ""
    try:
        return work(path)
    except Exception as exc:  # noqa: BLE001  (whatever went wrong, the user has to hear of it)
        message = str(exc) or type(exc).__name__
        return None
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
        if message:
            QtWidgets.QMessageBox.warning(parent, title, message)


class ImportNXPart:
    def GetResources(self):
        return {
            "MenuText": "Import NX, JT or Parasolid",
            "ToolTip": "Add a Siemens NX part or assembly (.prt), a JT, Parasolid (.x_t, .x_b) or PLM XML file "
                       "to the document",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        def work(path):
            if App.ActiveDocument is None:
                return nx_prt_import.open(path)
            return nx_prt_import.insert(path, App.ActiveDocument.Name)

        return _run("Import NX, JT or Parasolid", work)


class InspectNXPart:
    def GetResources(self):
        return {
            "MenuText": "Inspect NX, JT or Parasolid",
            "ToolTip": "List what a Siemens NX, JT, Parasolid or PLM XML file holds, and what of it cannot be read, "
                       "without opening it",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        def work(path):
            from .commands import show_information
            text = exchange_read.describe(path)
            show_information(text)
            return text

        return _run("Inspect NX, JT or Parasolid", work)


COMMANDS = {
    "NXStyle_ImportNXPart": ImportNXPart(),
    "NXStyle_InspectNXPart": InspectNXPart(),
}
