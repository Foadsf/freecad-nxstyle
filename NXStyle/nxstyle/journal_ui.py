# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's journal commands: Play Journal (Alt+F8, and Ctrl+U for Execute NXOpen), Record Journal, Stop Recording.

A journal is a Python program for NXOpen (nxstyle/nxopen). Playing one runs it on the open part; what it writes to
the listing window shows in the Information window. Recording writes the features made between Record and Stop,
whichever command made them.
"""

import os

import FreeCAD as App
import FreeCADGui as Gui

PREFERENCES = "User parameter:BaseApp/Preferences/Mod/NXStyle"
FILTER = "Journals (*.py *.FCMacro);;Python Files (*.py);;All Files (*)"

recording = {"part": None, "path": "", "before": set()}


def _widgets():
    from .qt import QtWidgets
    return QtWidgets


def last_folder():
    return App.ParamGet(PREFERENCES).GetString("JournalFolder", "") or os.path.expanduser("~")


def _remember(path):
    App.ParamGet(PREFERENCES).SetString("JournalFolder", os.path.dirname(path))


def play_file(path, args=()):
    """Play a journal with the user watching: its output in the Information window, its error in words."""
    from .commands import show_information
    from .nxopen import play
    from .nxopen.session import Session
    QtWidgets = _widgets()
    window = Session.GetSession().ListingWindow
    window._collect = True
    Gui.getMainWindow().statusBar().showMessage(f"Playing {os.path.basename(path)}")
    try:
        result = play.play(path, args)
    finally:
        window._collect = False
        Gui.getMainWindow().statusBar().clearMessage()
    lines = result.text()
    if result.output or result.notes:
        show_information("\n".join([*result.output, *([""] if result.output else []), *lines]))
    else:
        App.Console.PrintMessage(lines[0] + "\n")
    if not result.ok:
        App.Console.PrintError(lines[0] + "\n")
        QtWidgets.QMessageBox.warning(Gui.getMainWindow(), "Play Journal", lines[0])
    if App.ActiveDocument is not None:
        Gui.updateGui()
    return result


class PlayJournal:
    def GetResources(self):
        return {"MenuText": "Play Journal…", "Pixmap": "media-playback-start",
                "ToolTip": "Run a Python journal written for NX (NXOpen) on the open part (NX: Alt+F8)"}

    def IsActive(self):
        return not Gui.Control.activeDialog()

    def Activated(self):
        path, _filter = _widgets().QFileDialog.getOpenFileName(Gui.getMainWindow(), "Play Journal", last_folder(),
                                                               FILTER)
        if path:
            _remember(path)
            play_file(path)


def start_recording(path):
    """Remember what the part has now; Stop writes what came after."""
    from .nxopen import record
    from .nxopen.session import Session
    part = Session.GetSession().Parts.Work
    recording.update(part=part, path=path, before=record.names_of(part))
    App.Console.PrintMessage(f"Recording {path}: the features you make in {part.Leaf} go into it at Stop.\n")


def stop_recording():
    """Write the journal; (path, features that could not be written)."""
    from .nxopen import record
    part, path = recording["part"], recording["path"]
    try:
        title = os.path.splitext(os.path.basename(path))[0]
        text, lost = record.journal(part, recording["before"], title)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    finally:
        recording.update(part=None, path="", before=set())
    return path, lost


class RecordJournal:
    def GetResources(self):
        return {"MenuText": "Record Journal…", "Pixmap": "media-record",
                "ToolTip": "Write the features you make from now on as a Python journal for NX (NXOpen); "
                           "Stop Recording writes the file"}

    def IsActive(self):
        return App.ActiveDocument is not None and recording["part"] is None

    def Activated(self):
        path, _filter = _widgets().QFileDialog.getSaveFileName(
            Gui.getMainWindow(), "Record Journal", os.path.join(last_folder(), "journal.py"), "Python Files (*.py)")
        if path:
            path = path if path.lower().endswith(".py") else path + ".py"
            _remember(path)
            start_recording(path)


class StopJournal:
    def GetResources(self):
        return {"MenuText": "Stop Recording", "Pixmap": "media-playback-stop",
                "ToolTip": "Stop recording and write the journal"}

    def IsActive(self):
        return recording["part"] is not None

    def Activated(self):
        from .commands import show_information
        if not recording["part"]._alive():
            recording.update(part=None, path="", before=set())
            _widgets().QMessageBox.warning(Gui.getMainWindow(), "Stop Recording",
                                           "The part being recorded was closed, so there is nothing to write.")
            return
        try:
            path, lost = stop_recording()
        except OSError as err:
            _widgets().QMessageBox.warning(Gui.getMainWindow(), "Stop Recording", f"The journal was not written: {err}")
            return
        text = f"Journal written: {path}"
        if lost:
            text += "\n\nNot recorded (the journal says so in a comment):\n  " + "\n  ".join(lost)
        show_information(text)


COMMANDS = {"NXStyle_PlayJournal": PlayJournal(), "NXStyle_RecordJournal": RecordJournal(),
            "NXStyle_StopJournal": StopJournal()}