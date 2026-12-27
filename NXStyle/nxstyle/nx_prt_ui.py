# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX-Style UI commands and dialogs for native Siemens NX (.prt) and Parasolid import."""

from __future__ import annotations

import json
import os
from pathlib import Path

import FreeCAD as App
import FreeCADGui as Gui

from . import config, nx_prt_core as core, nx_prt_import
from .qt import QtWidgets

FILE_FILTER = "Siemens NX & Parasolid (*.prt *.x_b *.x_t *.xmt_bin *.xmt_txt);;All files (*)"


def _save_schema_dir_setting(folder: str) -> None:
    """Persist ``nx_prt_schema_dir`` in the NX profile's nxstyle.json."""
    try:
        cfg_path = Path(config.profile_dir()) / "config" / "nxstyle.json"
        data = {}
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        data["nx_prt_schema_dir"] = folder
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        config.get()["nx_prt_schema_dir"] = folder
    except Exception as exc:
        App.Console.PrintWarning(f"NXStyle: could not save nx_prt_schema_dir: {exc}\n")


def ask_schema_path(filename: str, err: core.SchemaNotFoundError) -> str | None:
    """Ask the user for their Parasolid schema file/folder when one is not yet configured."""
    parent = Gui.getMainWindow() if getattr(App, "GuiUp", False) else None
    msg = (
        f"Opening {Path(filename).name} requires Parasolid schema {err.schema_text!r} "
        f"(base {err.embedded_base}).\n\n"
        "NX-Style does not bundle proprietary Parasolid schema files. "
        "Select a .sch_txt file (or folder containing it) to decode this part now "
        "and remember the folder for future imports."
    )
    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("Import NX Part - Parasolid Schema Required")
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setText(msg)
    browse = box.addButton("Locate Schema...", QtWidgets.QMessageBox.AcceptRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    box.exec()
    if box.clickedButton() is not browse:
        return None
    picked, _ = QtWidgets.QFileDialog.getOpenFileName(
        parent,
        f"Select Parasolid Schema ({err.schema_text}.sch_txt)",
        "",
        "Parasolid Schema (*.sch_txt);;All files (*)",
    )
    if not picked:
        return None
    _save_schema_dir_setting(str(Path(picked).resolve().parent))
    return picked


class ImportNXPart:
    def GetResources(self):
        return {
            "MenuText": "Import NX Part (.prt)",
            "ToolTip": "Open or import a Siemens NX .prt or Parasolid .x_b/.x_t file as native OCCT solids",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from .commands import show_information

        parent = Gui.getMainWindow()
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent, "Import Siemens NX Part / Parasolid", "", FILE_FILTER
        )
        if not path:
            return None
        try:
            doc = App.ActiveDocument
            if doc is None:
                doc = nx_prt_import.open(path)
                probe = core.probe_file(path)
                show_information(nx_prt_import.format_probe_report(probe))
            else:
                probe, solids = nx_prt_import.import_into_document(doc, path)
                show_information(nx_prt_import.format_import_report(probe, solids))
            return doc
        except core.SchemaNotFoundError as err:
            chosen = ask_schema_path(path, err)
            if not chosen:
                return None
            try:
                doc = App.ActiveDocument
                if doc is None:
                    doc = nx_prt_import.open(path, schema_path=chosen)
                else:
                    probe, solids = nx_prt_import.import_into_document(doc, path, schema_path=chosen)
                    show_information(nx_prt_import.format_import_report(probe, solids))
                return doc
            except Exception as exc:
                QtWidgets.QMessageBox.warning(parent, "Import NX Part", str(exc))
                return None
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Import NX Part", str(exc))
            return None


class InspectNXPart:
    def GetResources(self):
        return {
            "MenuText": "Inspect NX Part (.prt)",
            "ToolTip": "Probe a Siemens NX .prt SPLMSSTR container and inspect its Parasolid headers and streams",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from .commands import show_information

        parent = Gui.getMainWindow()
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent, "Inspect Siemens NX Part (.prt)", "", FILE_FILTER
        )
        if not path or not os.path.isfile(path):
            return None
        try:
            probe = core.probe_file(path)
            show_information(nx_prt_import.format_probe_report(probe))
            return probe
        except Exception as exc:
            QtWidgets.QMessageBox.warning(parent, "Inspect NX Part", str(exc))
            return None


COMMANDS = {
    "NXStyle_ImportNXPart": ImportNXPart(),
    "NXStyle_InspectNXPart": InspectNXPart(),
}
