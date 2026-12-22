# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's Tolerances tab: the accuracy that a mechanism's tolerances and play leave, and the clearance
between its parts over a motion."""

import FreeCAD as App
import FreeCADGui as Gui

from . import background, motion_doc, motion_ui
from .qt import Qt, QtWidgets


def accuracy():
    """Analyse the selected Accuracy Requirement, or all of the Solution's."""
    from . import motion_panels, tolerance_fc
    title = "Accuracy Analysis"
    sim = motion_ui.current()
    if sim is None:
        return None
    chosen = [o for o in Gui.Selection.getSelection() if motion_doc.kind_of(o) == "Accuracy"]
    wanted = chosen or tolerance_fc.elements(sim, "Accuracy")
    if not wanted:
        motion_ui.tell(f"{title}\n\n{sim.Label} has no Accuracy Requirement. Add one with Tolerances > Accuracy Requirement.")
        return None
    solution = reading = None
    if any(e.Position == "Over the Motion" for e in wanted):
        found = motion_ui.result(title, sim)
        if not found:
            return None
        solution, reading = found.solution, found.reading
    outcomes = motion_ui.attempt(title, lambda: [
        tolerance_fc.analyse(e, sim, reading or motion_doc.read(sim), solution) for e in wanted])
    if not outcomes:
        return None
    motion_ui.tell("\n\n\n".join(o.text for o in outcomes))
    window = AccuracyWindow(outcomes, motion_panels.figure_canvas())
    window.show()
    return window


class AccuracyWindow(QtWidgets.QDialog):
    """The simulated assemblies' errors, what they come from, and the error over the motion."""

    def __init__(self, outcomes, matplotlib):
        super().__init__(Gui.getMainWindow())
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setObjectName("NXMotionAccuracy")
        self.setWindowTitle("Accuracy")
        self.resize(980, 620)
        Figure, Canvas, Toolbar = matplotlib
        self.outcomes = outcomes
        self.box = QtWidgets.QComboBox()
        self.box.setObjectName("accuracyRequirement")
        self.box.addItems([o.label for o in outcomes])
        self.box.setVisible(len(outcomes) > 1)
        self.figure = Figure(layout="constrained")
        self.canvas = Canvas(self.figure)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(self.box)
        lay.addWidget(Toolbar(self.canvas, self))
        lay.addWidget(self.canvas, 1)
        self.box.currentIndexChanged.connect(self.draw)
        self.draw()

    def draw(self, *_args):
        import numpy as np
        o = self.outcomes[max(self.box.currentIndex(), 0)]
        a, unit = o.accuracy, o.unit
        self.figure.clear()
        grid = self.figure.add_gridspec(2 if o.series else 1, 2)
        axes = self.figure.add_subplot(grid[0, 0])
        axes.hist(a.samples * o.scale, bins=80, alpha=0.75)
        axes.set_xlabel(f"Error [{unit}]")
        axes.set_ylabel("Assemblies")
        axes.set_title(f"{len(a.samples)} simulated assemblies", fontsize="medium")
        ends = [a.worst * o.scale] if a.unit is None else [a.worst * o.scale, -a.worst * o.scale]
        for k, x in enumerate(ends):
            axes.axvline(x, color="0.35", linestyle="--", linewidth=1.2, label="Worst case" if k == 0 else None)
        if a.limit:
            for k, x in enumerate([a.limit * o.scale] if a.unit is None else [a.limit * o.scale, -a.limit * o.scale]):
                axes.axvline(x, color="tab:red", linewidth=1.4, label="Largest allowed" if k == 0 else None)
        axes.legend(fontsize="small")
        axes = self.figure.add_subplot(grid[0, 1])
        order = np.argsort(a.effects)[-12:]
        axes.barh([a.study.deviations[k].name for k in order], a.effects[order] * o.scale)
        axes.tick_params(axis="y", labelsize="small")
        axes.set_xlabel(f"Largest effect [{unit}]")
        axes.set_title("What the error comes from", fontsize="medium")
        if o.series:
            t, worst, rss = o.series
            axes = self.figure.add_subplot(grid[1, :])
            axes.plot(t, worst * o.scale, label="Worst case", linewidth=1.6)
            axes.plot(t, rss * o.scale, label="RSS", linewidth=1.6)
            if a.limit:
                axes.axhline(a.limit * o.scale, color="tab:red", linewidth=1.4, label="Largest allowed")
            axes.set_xlabel("Time [s]")
            axes.set_ylabel(f"Error [{unit}]")
            axes.grid(True, alpha=0.3)
            axes.margins(x=0)
            axes.legend(fontsize="small")
        self.canvas.draw_idle()


# ------------------------------------------------------------------ clearance over the motion
def clearance_set():
    """The Clearance Set to use: the selected one, or the document's last; None when there is none."""
    from . import clearance
    found = clearance.sets(App.ActiveDocument)
    chosen = [o for o in Gui.Selection.getSelection() if o in found]
    return (chosen or found[-1:] or [None])[0]


def clearance_over_motion(done=None):
    from . import motion_clearance
    title = "Clearance over Motion"
    sim = motion_ui.current()
    found = sim and motion_ui.result(title, sim)
    if not found:
        return None
    cset, solution, reading = clearance_set(), found.solution, found.reading

    def prepare():
        motion_doc.restore(sim)
        return motion_clearance.gather(reading, cset)
    ready = motion_ui.attempt(title, prepare)
    if ready is None:
        return None
    pairs, notes = ready
    poses, where = (solution.Q, solution.d), (sim.Document.Name, sim.Name)

    def finished(rows):
        if where[0] not in App.listDocuments() or App.getDocument(where[0]).getObject(where[1]) is None:
            return
        source = (f"Clearance Set {cset.Label}, zone {float(cset.ClearanceZone):g} mm." if cset is not None else
                  "All parts, without a clearance zone. A Clearance Set (Assemblies > Assembly Clearance) in the document sets "
                  "a zone and leaves pairs out.")
        motion_ui.tell(f"{motion_clearance.report(rows, solution.time, sim.Label, notes)}\n{source}")
        if done:
            done(rows)
        elif not Gui.Control.activeDialog():
            motion_ui.show(ClearancePanel(sim, found, rows))
    return background.Task(f"Clearance of {sim.Label}", lambda cancelled, progress: motion_clearance.check(
        pairs, poses, cancelled, progress), finished).start()


class ClearancePanel:
    """The pairs; choosing one shows the parts where it is worst."""

    def __init__(self, sim, result, rows):
        from . import motion_panels
        self.sim, self.reading, self.solution, self.rows = sim, result.reading, result.solution, rows
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Clearance over Motion")
        lay = QtWidgets.QVBoxLayout(self.form)
        self.table = t = QtWidgets.QTableWidget(len(rows), 4)
        t.setObjectName("motionClearance")
        t.setHorizontalHeaderLabels(["Pair", "Worst", "Distance", "at s"])
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        t.verticalHeader().hide()
        for k, p in enumerate(rows):
            kind = p.kind or "clear"
            for c, text in enumerate((f"{p.a.Label}, {p.b.Label}", kind, f"{p.distance:.3f} mm" if not p.volume else
                                      f"-{p.penetration:.3f} mm", f"{self.solution.time[p.at]:.4g}")):
                item = QtWidgets.QTableWidgetItem(text)
                if p.worse:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                item.setToolTip(text)
                t.setItem(k, c, item)
        head = t.horizontalHeader()
        for c in range(1, 4):
            head.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        head.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        t.setMinimumHeight(min(len(rows), 12) * t.verticalHeader().defaultSectionSize() + 44)
        t.currentCellChanged.connect(lambda row, *_a: self.show(row))
        lay.addWidget(t)
        self.label = QtWidgets.QLabel("Choose a pair to see the parts where it is worst. Bold: a problem that the motion "
                                      "causes and that is not there as drawn.")
        self.label.setWordWrap(True)
        lay.addWidget(self.label)
        self.hidden, self.row, self.is_open = motion_panels.hide_markers(sim.Assembly), -1, True

    def getStandardButtons(self):
        close = QtWidgets.QDialogButtonBox.Close
        return int(getattr(close, "value", close))

    def show(self, row):
        if not 0 <= row < len(self.rows):
            return
        p, self.row = self.rows[row], row
        if not motion_doc.show(self.sim, self.reading, self.solution.pose(p.at)):
            return                                           # the Solution or its document is gone
        Gui.Selection.clearSelection()
        for o in (p.a.obj, p.b.obj):
            if hasattr(o, "root"):
                Gui.Selection.addSelection(o.root.Document.Name, o.root.Name, o.sub)
            else:
                Gui.Selection.addSelection(o.Document.Name, o.Name)

    def redraw(self):
        if self.row >= 0:
            motion_doc.show(self.sim, self.reading, self.solution.pose(self.rows[self.row].at))

    def _end(self):
        from . import motion_panels
        self.is_open = False
        try:
            Gui.Selection.clearSelection()
            motion_panels.show_markers(self.hidden)
            motion_doc.leave(self.sim, self.reading)
        finally:
            Gui.Control.closeDialog()
        return True

    def accept(self):
        return self._end()

    def reject(self):
        return self._end()


Command = motion_ui.Command
COMMANDS = {
    "NXStyle_MotionLengthTolerance": Command(
        "Length Tolerance", "How far the distance between two joints of a part may be from its size", "length_tolerance",
        lambda: motion_ui.new_element("LengthTolerance"), "idle"),
    "NXStyle_MotionJointTolerance": Command(
        "Joint Tolerance", "The play in a joint, where its axis may lie on each part, and the error of its drive",
        "joint_tolerance", lambda: motion_ui.new_element("JointTolerance"), "idle"),
    "NXStyle_MotionAccuracyRequirement": Command(
        "Accuracy Requirement", "Which point or joint has to be accurate, in which direction, and how much", "accuracy",
        lambda: motion_ui.new_element("Accuracy"), "idle"),
    "NXStyle_MotionAccuracy": Command(
        "Accuracy Analysis", "The error that the tolerances and the play can cause: each one's share, worst case, RSS and "
        "a Monte Carlo simulation, as drawn or over the solved motion", "accuracy_run", accuracy, "idle"),
    "NXStyle_MotionClearance": Command(
        "Clearance over Motion", "The smallest distance or the interference between the parts over the solved motion, and "
        "when; the document's Clearance Set says which pairs and how close", "clearance", clearance_over_motion, "idle"),
}
