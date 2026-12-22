# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's Optimization tab: the space a motion needs, and dimensions or settings found for a goal."""

import FreeCAD as App
import FreeCADGui as Gui

from . import background, jmodelica, motion_doc, motion_ui
from .motion_core import MotionError
from .qt import Qt, QtWidgets

QUIET = (jmodelica.JModelicaError, MotionError)


def _open(where):
    """Whether the document and Solution a task began with are still there."""
    return where[0] in App.listDocuments() and App.getDocument(where[0]).getObject(where[1]) is not None


# ------------------------------------------------------------------ the space of a motion
def claims_over_motion(done=None):
    from . import motion_space
    title = "Volume Claims over Motion"
    sim = motion_ui.current()
    found = sim and motion_ui.result(title, sim)
    if not found:
        return None
    checks = motion_ui.attempt(title, lambda: motion_space.claim_checks(found.reading))
    if checks is None:
        return None
    solution, where, label = found.solution, (sim.Document.Name, sim.Name), sim.Label

    def finished(rows):
        if not _open(where):
            return
        motion_ui.tell(motion_space.claims_report(rows, solution.time, label))
        if done:
            done(rows)
    return background.Task(title, lambda cancelled, progress: motion_space.check_claims(
        checks, (solution.Q, solution.d), cancelled, progress), finished, quiet=QUIET).start()


class SweepPanel:
    """Which parts, how many positions, and whether the space is reserved."""

    def __init__(self, sim, result):
        self.sim, self.result = sim, result
        chosen = {o.Name for o in Gui.Selection.getSelection()}
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Swept Volume")
        lay = QtWidgets.QFormLayout(self.form)
        self.parts = QtWidgets.QListWidget()
        self.parts.setObjectName("sweptParts")
        for c in result.reading.parts:
            if result.reading.link_of[c.obj.Name]:
                item = QtWidgets.QListWidgetItem(c.obj.Label)
                item.setData(Qt.UserRole, c.obj.Name)
                item.setCheckState(Qt.Checked if c.obj.Name in chosen else Qt.Unchecked)
                self.parts.addItem(item)
        self.parts.setMaximumHeight(170)
        self.count = QtWidgets.QSpinBox()
        self.count.setObjectName("sweptPositions")
        self.count.setRange(2, 200)
        self.count.setValue(36)
        self.count.setToolTip("Spread over the motion. More follow it closer and take longer")
        self.claim = QtWidgets.QCheckBox("Reserve it as a Volume Claim")
        self.claim.setObjectName("sweptClaim")
        self.claim.setToolTip("Keep-in for these parts: Check Volume Claims then reports every other part in it")
        self.message = QtWidgets.QLabel("The space that the parts pass through together, as one solid.")
        self.message.setObjectName("sweptMessage")
        self.message.setWordWrap(True)
        lay.addRow("Parts", self.parts)
        lay.addRow("Positions", self.count)
        lay.addRow(self.claim)
        lay.addRow(self.message)

    def accept(self):
        items = [self.parts.item(k) for k in range(self.parts.count())]
        names = [i.data(Qt.UserRole) for i in items if i.checkState() == Qt.Checked]
        if not names:
            self.message.setText("Check at least one part.")
            return False
        Gui.Control.closeDialog()
        self.task = swept_volume(self.sim, self.result, names, self.count.value(), self.claim.isChecked())
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


def swept_volume(sim, result, names, count, claim=False, done=None):
    """Make the swept volume of the component objects ``names`` in the background."""
    from . import motion_space
    title, doc = "Swept Volume", sim.Document
    motion_doc.restore(sim)
    parts = [c.obj for c in result.reading.parts if c.obj.Name in names]
    shapes, solution = motion_space.bodies(result.reading, parts), result.solution
    where = (doc.Name, sim.Name)

    def finished(swept):
        if _open(where):
            o = make_swept(doc, parts, result.reading, swept, claim)
            motion_ui.tell(swept_report(o, parts, shapes, swept, claim))
            if done:
                done(o)
    return background.Task(title, lambda cancelled, progress: motion_space.sweep(
        shapes, (solution.Q, solution.d), count, cancelled, progress), finished, quiet=QUIET).start()


def make_swept(doc, parts, reading, swept, claim):
    from . import claims
    names = ", ".join(p.Label for p in parts)
    doc.openTransaction("Swept Volume")
    o = doc.addObject("Part::Feature", "SweptVolume")
    o.Label = f"Swept volume of {names}"
    shape = swept.shape.copy()
    shape.Placement = reading.home.multiply(shape.Placement)
    o.Shape = shape
    o.addProperty("App::PropertyLinkListGlobal", "SweptBy", "Swept Volume", "The parts that pass through it")
    o.SweptBy = parts
    if o.ViewObject is not None:
        o.ViewObject.ShapeColor, o.ViewObject.Transparency = (0.85, 0.55, 0.10), 70
    if claim:
        claims.create(doc, f"motion of {names}", parts, source=o)
        o.Visibility = False
    doc.recompute()
    doc.commitTransaction()
    return o


def swept_report(o, parts, shapes, swept, claim):
    b = o.Shape.BoundBox
    return "\n".join([
        f"Swept Volume: {o.Label}", "", f"{swept.count} positions joined into {o.Shape.Volume:,.0f} mm³; the parts themselves "
        f"have {sum(s.Volume for _k, s in shapes):,.0f} mm³.",
        f"Box: {b.XLength:.2f} x {b.YLength:.2f} x {b.ZLength:.2f} mm.",
        f"At the other positions of the motion a part can stick out of it by at most {swept.gap:.3g} mm; more positions make that "
        "less.", *(["", "Reserved as a Volume Claim for these parts. Check Volume Claims reports every other part in it. Its "
                    "Margin can take up what lies between the positions."] if claim else [])])


def ask_swept():
    title = "Swept Volume"
    sim = motion_ui.current()
    found = sim and motion_ui.result(title, sim)
    if found:
        motion_ui.show(SweepPanel(sim, found))


# ------------------------------------------------------------------ optimization
class OptimizePanel:
    """What will be varied and aimed at, and how long to search."""

    def __init__(self, sim, study):
        self.sim, self.study = sim, study
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Optimize")
        lay = QtWidgets.QFormLayout(self.form)
        text = ["<b>Variables</b>"] + [f"{v.name}: {v.low:g} to {v.high:g} {v.unit}, now {v.start:g}"
                                       + (f", multiples of {v.step:g}" if v.step else "") for v in study.variables]
        text += ["<br><b>Goals</b>"] + [f"{g.aim}{f' {g.limit:g} {g.unit}' if g.is_limit else ''}: {g.name}"
                                        for g in study.goals]
        about = QtWidgets.QLabel("<br>".join(text))
        about.setObjectName("optimizeSummary")
        about.setWordWrap(True)
        self.starts = QtWidgets.QSpinBox()
        self.starts.setObjectName("optimizeStarts")
        self.starts.setRange(1, 50)
        self.starts.setToolTip("The first is the present design. Others, spread over the limits, can find a better region")
        self.designs = QtWidgets.QSpinBox()
        self.designs.setObjectName("optimizeDesigns")
        self.designs.setRange(5, 10000)
        self.designs.setValue(300)
        self.designs.setToolTip("Every design is rebuilt, and simulated when a goal is about the motion")
        lay.addRow(about)
        lay.addRow("Starting points", self.starts)
        lay.addRow("Largest number of designs", self.designs)

    def accept(self):
        starts, designs = self.starts.value(), self.designs.value()
        Gui.Control.closeDialog()
        self.task = run(self.sim, self.study, starts, designs)
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


def ask_optimize():
    from . import optimize_fc
    title = "Optimize"
    sim = motion_ui.current()
    if sim is None:
        return None

    def prepare():
        study = optimize_fc.Study(sim)
        if study.moves:
            study.installation = jmodelica.require(motion_ui.home())
        aims = [g for g in study.goals if not g.is_limit]
        if len(aims) != 1:
            raise MotionError("Minimize or maximize one Goal, and make the others limits (At Most, At Least)."
                              + (f" Now there are {len(aims)}: {', '.join(g.name for g in aims)}." if aims else ""))
        return study
    study = motion_ui.attempt(title, prepare)
    if study is None:
        return None
    panel = OptimizePanel(sim, study)
    motion_ui.show(panel)
    return panel


def run(sim, study, starts=1, limit=300, done=None):
    """Search in the background; the document is rebuilt for each design and put back after it."""
    from . import optimize_fc
    title, where = "Optimize", (sim.Document.Name, sim.Name)
    label, task = sim.Label, []

    def redraw():
        """FreeCAD's joint markers, which stay where the last trial had them."""
        from . import motion_fc
        for j in motion_fc.joint_objects(sim.Assembly)[1] if _open(where) else ():
            show = getattr(j.ViewObject.Proxy, "redrawJointPlacements", None)
            if show:
                show(j)

    def finished(result):
        redraw()
        if not _open(where):
            return
        motion_ui.tell(optimize_fc.report(result, label))
        if done:
            done(result)
        elif result.best is not result.first and not Gui.Control.activeDialog():
            motion_ui.show(ResultPanel(sim, study, result))

    def failed(message):
        redraw()
        motion_ui.tell(f"{title}: {label}\n\n{message}")
    task.append(background.Task(f"{title} {label}", lambda cancelled, progress: study.run(
        starts, limit, cancelled, progress, task[0].in_freecad), finished, failed, redraw, QUIET, modal=True))
    return task[0].start()


class ResultPanel:
    """The best design next to the present one; OK takes it over."""

    def __init__(self, sim, study, result):
        from . import optimize_fc
        self.sim, self.study, self.result = sim, study, result
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Best Design")
        lay = QtWidgets.QVBoxLayout(self.form)
        changed, reached = optimize_fc.rows(result)
        rows = [(n, a, b, unit, remark) for n, a, b, unit, remark in changed] + [
            (n, a, b, unit, remark) for n, _aim, a, b, unit, remark in reached]
        self.table = t = QtWidgets.QTableWidget(len(rows), 3)
        t.setObjectName("bestDesign")
        t.setHorizontalHeaderLabels(["", "Now", "Best"])
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.verticalHeader().hide()
        for r, (name, a, b, unit, remark) in enumerate(rows):
            for c, text in enumerate((name, f"{a:.5g} {unit}", f"{b:.5g} {unit}")):
                item = QtWidgets.QTableWidgetItem(text.rstrip())
                item.setToolTip(f"{text}{', ' + remark if remark else ''}")
                if c == 2:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                t.setItem(r, c, item)
        head = t.horizontalHeader()
        head.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for c in (1, 2):
            head.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        t.setMinimumHeight(min(len(rows), 12) * t.verticalHeader().defaultSectionSize() + 44)
        lay.addWidget(t)
        label = QtWidgets.QLabel(("" if result.best.feasible else "<b>It does not keep every limit.</b> ")
                                 + "OK changes the model to the best design; Undo takes that back. Cancel leaves it as it is.")
        label.setWordWrap(True)
        lay.addWidget(label)

    def accept(self):
        Gui.Control.closeDialog()
        motion_ui.attempt("Optimize", lambda: self.study.apply(self.result.best.x))
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


Command = motion_ui.Command
COMMANDS = {
    "NXStyle_DesignVariable": Command(
        "Variable", "A dimension or setting that Optimize may change: a spreadsheet's value, a sketch's named dimension, a "
        "feature's length, or a number of the Solution's drivers, springs and loads", "variable",
        lambda: motion_ui.new_element("DesignVariable"), "idle"),
    "NXStyle_DesignGoal": Command(
        "Goal", "What Optimize aims at or keeps to: mass, volume, the space of the motion, a result such as a driver's "
        "torque, the clearance, or the Volume Claims", "goal", lambda: motion_ui.new_element("DesignGoal"), "idle"),
    "NXStyle_Optimize": Command(
        "Optimize", "Find the values of the Variables that reach the Goal within the limits; every design is rebuilt and "
        "its motion solved", "optimize", ask_optimize, "idle"),
    "NXStyle_SweptVolume": Command(
        "Swept Volume", "The space that parts pass through during the solved motion, as a solid, and reserved as a Volume "
        "Claim on request", "swept", ask_swept, "idle"),
    "NXStyle_ClaimsOverMotion": Command(
        "Volume Claims over Motion", "Whether every part stays in its Volume Claim and out of the others at every position "
        "of the solved motion", "claims", claims_over_motion, "idle"),
}
