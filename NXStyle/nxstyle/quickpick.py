# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX QuickPick: hold MB1 still over overlapping geometry and pick from the list of everything under the
cursor, nearest first. Each row names the element and the occurrence it belongs to, so two links to the
same part are told apart; a row the selection filter or the command refuses is greyed with the reason.
In sketch edit the rows name the sketch elements (Line 3, Arc 2 (construction), Point of
Circle 1) alongside whatever solid geometry lies under them, as NX's QuickPick does there."""

import FreeCAD as App
import FreeCADGui as Gui

from . import selection_filter as sf
from .qt import QtCore, QtWidgets, Qt

_last = None


def _clear_last(menu):
    global _last
    if _last is menu:
        _last = None


def last():
    """The QuickPick list shown last (for tests), or None."""
    return _last


class QuickPick(QtWidgets.QMenu):
    def __init__(self, rows, parent=None):
        super().__init__(parent or Gui.getMainWindow())
        self.setObjectName("NXQuickPick")
        self.setAttribute(Qt.WA_DeleteOnClose)   # no hidden menu (and its rows) left behind
        self.setToolTipsVisible(True)
        self.rows = rows
        self.chosen = None
        title = self.addAction(f"QuickPick: {len(rows)} under the cursor")
        title.setEnabled(False)
        self.addSeparator()
        self.row_actions = []
        for i, r in enumerate(rows):
            text = r["label"] if r["ok"] else f"{r['label']}   (refused: {r['reason']})"
            act = self.addAction(text)
            act.setData(i)
            act.setEnabled(bool(r["ok"]))
            act.setToolTip(r["reason"] or "Select this one")
            act.triggered.connect(lambda _=False, k=i: self.choose(k))
            self.row_actions.append(act)
        self.hovered.connect(self._preselect)
        self.aboutToHide.connect(Gui.Selection.clearPreselection)

    def default(self):
        """Index of the row a click picks: the nearest allowed one."""
        return next((i for i, r in enumerate(self.rows) if r["ok"]), None)

    def _preselect(self, act):
        i = act.data()
        if i is None or not isinstance(i, int) or not self.rows[i]["ok"]:
            return
        r = self.rows[i]
        try:
            Gui.Selection.setPreselection(App.getDocument(r["doc"]).getObject(r["top"]), r["sub"])
        except Exception:
            pass

    def choose(self, i):
        r = self.rows[i]
        if not r["ok"]:
            return False
        self.chosen = r
        self.hide()
        # In sketch edit a plain pick replaces the selection (the sketch task dialog
        # being open must not turn the choice into an addition); a collecting dialog
        # keeps collecting.
        clear = None
        try:
            edited = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument else None
            if edited is not None and edited.Object.isDerivedFrom("Sketcher::SketchObject"):
                clear = True
        except Exception:
            pass
        return sf.select_row(r, clear=clear)


def open_at(view, xy, global_pos=None):
    """Show QuickPick for the Coin pixel xy of view; None when there is nothing to choose between."""
    global _last
    rows = sf.rows_at(view, xy)
    if len(rows) < 2:
        return None
    if _last is not None:
        try:
            _last.close()
            _last.deleteLater()
        except RuntimeError:
            pass
    menu = QuickPick(rows)
    _last = menu
    menu.destroyed.connect(lambda _obj=None: _clear_last(menu))
    if global_pos is None:
        global_pos = Gui.getMainWindow().mapToGlobal(QtCore.QPoint(200, 200))
    menu.popup(global_pos)
    return menu
