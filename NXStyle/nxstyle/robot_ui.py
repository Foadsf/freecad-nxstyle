# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's Robotics tab: position an arm by its joints or by its tool, teach moves, and look at
the reachable space. The arm is robot_core.Robot, made from the assembly in robot_fc."""

import numpy as np

import FreeCADGui as Gui

from . import motion_doc, motion_fc, motion_ui
from .qt import Qt, QtWidgets


def _tool(title):
    """(Solution, Robot Tool) or None after saying what is missing."""
    from . import robot_fc
    sim = motion_ui.current(quiet=True)
    if sim is None:
        motion_ui.tell(f"{title}\n\nStart with Robotics > Robot Tool: which point of the arm to position.")
        return None
    tool = motion_ui.attempt(title, lambda: robot_fc.tool_of(sim))
    return tool and (sim, tool)


def compact(box):
    """A grid in ``box`` that leaves the dialog low enough for a laptop's screen."""
    grid = QtWidgets.QGridLayout(box)
    grid.setVerticalSpacing(2)
    grid.setContentsMargins(6, 2, 6, 4)
    return grid


class PositionPanel:
    """The arm in a position: set by the joints, or by the tool with inverse kinematics. Teaches Robot Moves."""

    def __init__(self, sim, tool):
        from . import motion_panels, robot_fc
        from .motion_core import MotionError
        self.fc, self.sim, self.tool = robot_fc, sim, tool
        self.has_mass, self.why = True, ""
        motion_doc.restore(sim)
        own = [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == "Link"]
        gravity = motion_doc.vector(sim.Gravity)
        try:
            self.reading = motion_fc.read(sim.Assembly, gravity, motion_doc.overrides(own))
        except MotionError as e:                             # positions need no mass
            self.reading = motion_fc.read(sim.Assembly, gravity, masses=False)
            self.has_mass, self.why = False, str(e)
        self.robot = r = robot_fc.robot(tool, self.reading)
        self.q = np.zeros(r.n)
        self.found = None
        spin = motion_panels.spin
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Robot Position")
        lay = QtWidgets.QVBoxLayout(self.form)

        box = QtWidgets.QGroupBox("Tool")
        grid = compact(box)
        self.target = []
        for k, (name, unit) in enumerate((("X", "mm"), ("Y", "mm"), ("Z", "mm"), ("Roll", "deg"), ("Pitch", "deg"),
                                          ("Yaw", "deg"))):
            field = spin(0, 4, -1e6, 1e6, f"tool{name}")
            field.setSuffix(f" {unit}")
            field.setKeyboardTracking(False)
            field.valueChanged.connect(self._tool_typed)
            column = 0 if k < 3 else 2
            grid.addWidget(QtWidgets.QLabel(name), k % 3, column)
            grid.addWidget(field, k % 3, column + 1)
            self.target.append(field)
        self.point_only = QtWidgets.QCheckBox("Any direction")
        self.point_only.setObjectName("toolAnyDirection")
        self.point_only.setToolTip("Only the tool's point counts; its direction is left to the arm")
        self.point_only.setChecked(r.n < 6)
        self.pick = QtWidgets.QPushButton("To Selected Point")
        self.pick.setObjectName("toolPick")
        self.pick.setToolTip("The tool goes to the selected vertex, circle centre or face")
        self.pick.clicked.connect(self._pick)
        grid.addWidget(self.point_only, 3, 0, 1, 2)
        grid.addWidget(self.pick, 3, 2, 1, 2)
        grid.addWidget(QtWidgets.QLabel("Solution"), 4, 0)
        self.solutions = QtWidgets.QComboBox()
        self.solutions.setObjectName("toolSolutions")
        self.solutions.setToolTip("The positions of the arm that put the tool there")
        self.solutions.activated.connect(self._choose)
        grid.addWidget(self.solutions, 4, 1, 1, 3)
        lay.addWidget(box)
        self.message = QtWidgets.QLabel()
        self.message.setObjectName("robotMessage")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)

        box = QtWidgets.QGroupBox("Joints")
        grid = compact(box)
        self.joints, self.sliders = [], []
        low, high = robot_fc.to_shown(r, r.low), robot_fc.to_shown(r, r.high)
        now = robot_fc.to_shown(r, self.q)
        for k, name in enumerate(r.names):
            wide = max(200.0, r.size * 1000) if r.slides[k] else 360.0
            a, b = (low[k] if np.isfinite(low[k]) else -wide), (high[k] if np.isfinite(high[k]) else wide)
            field = spin(now[k], 4, a, b, f"joint{k + 1}")
            field.setSuffix(" mm" if r.slides[k] else " deg")
            field.setKeyboardTracking(False)
            slider = QtWidgets.QSlider(Qt.Horizontal)
            slider.setObjectName(f"jointSlider{k + 1}")
            slider.setRange(int(round(a * 10)), int(round(b * 10)))
            slider.setValue(int(round(now[k] * 10)))
            grid.addWidget(QtWidgets.QLabel(name), k, 0)
            grid.addWidget(slider, k, 1)
            grid.addWidget(field, k, 2)
            field.valueChanged.connect(self._joints_typed)
            slider.valueChanged.connect(lambda v, f=field: f.setValue(v / 10))
            self.joints.append(field)
            self.sliders.append(slider)
        lay.addWidget(box)

        box = QtWidgets.QGroupBox("Move to here")
        grid = compact(box)
        self.motion = QtWidgets.QComboBox()
        self.motion.setObjectName("moveMotion")
        self.motion.addItems(["Point to Point", "Straight Line"])
        self.duration = spin(0.0 if tool.JointSpeed or tool.SlideSpeed else 1.0, 4, 0, 1e6, "moveDuration")
        self.duration.setSuffix(" s")
        self.duration.setToolTip("0: the shortest that the Robot Tool's largest speeds allow")
        self.add = QtWidgets.QPushButton("Add Move")
        self.add.setObjectName("moveAdd")
        self.add.setToolTip("A Robot Move of the Solution, after the last one. Solve then gives the joints' torques")
        self.add.clicked.connect(self.add_move)
        for k, w in enumerate((self.motion, self.duration, self.add)):
            grid.addWidget(w, 0, k)
        lay.addWidget(box)
        row = QtWidgets.QHBoxLayout()
        for name, text, tip, action in (
                ("robotReport", "Report", "Tool, Jacobian, singularity, holding torques and mass matrix of this position",
                 self.report),
                ("robotDesign", "As Drawn", "Back to the position the assembly is drawn in", lambda: self.go(np.zeros(r.n)))):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            b.setToolTip(tip)
            b.clicked.connect(action)
            row.addWidget(b)
        lay.addLayout(row)

        self.hidden = motion_panels.hide_markers(sim.Assembly)
        self.go(self.q)
        self.is_open = True

    def getStandardButtons(self):
        close = QtWidgets.QDialogButtonBox.Close
        return int(getattr(close, "value", close))

    # ---------------------------------------------------------------- positions
    def go(self, q, target=True):
        """Show the arm at q. ``target``: the tool's fields follow."""
        r = self.robot
        self.q = np.array(q, float)
        for field, slider, value in zip(self.joints, self.sliders, self.fc.to_shown(r, self.q)):
            for w, v in ((field, value), (slider, int(round(value * 10)))):
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
        if target:
            for field, value in zip(self.target, self.fc.tool_text(r, self.q)):
                field.blockSignals(True)
                field.setValue(value)
                field.blockSignals(False)
            self.found = None
            self.solutions.clear()
            self.say(self.fc.singular_text(r, self.q))
        motion_doc.show(self.sim, self.reading, r.pose(self.q))

    def redraw(self):
        self.go(self.q, target=False)

    def say(self, text):
        self.message.setText(text)

    def _joints_typed(self, *_args):
        self.go(self.fc.from_shown(self.robot, [w.value() for w in self.joints]))

    def _tool_typed(self, *_args):
        values = [w.value() for w in self.target]
        point = np.array(values[:3]) / 1000
        free = self.point_only.isChecked()
        self.found = found = self.robot.inverse(point, None if free else self.fc.axes_from(*values[3:]), self.q,
                                                "position" if free else "pose")
        self.solutions.clear()
        for q in found.inside:
            self.solutions.addItem(", ".join(f"{v:.4g}" for v in self.fc.to_shown(self.robot, q)))
        text = found.text(self.robot)
        if found:
            self.go(found.inside[0], target=False)
            warning = self.fc.singular_text(self.robot, self.q)
            text += ". " + warning if warning else "."
        self.say(text)

    def _choose(self, k):
        if self.found and 0 <= k < len(self.found.inside):
            self.go(self.found.inside[k], target=False)

    def _pick(self):
        from . import motion_panels
        points = motion_panels.picked(self.reading)[2]
        if not points:
            self.say("Select a vertex, a circular edge or a face first.")
            return
        for field, value in zip(self.target, points[-1]):
            field.blockSignals(True)
            field.setValue(value)
            field.blockSignals(False)
        self._tool_typed()

    # ---------------------------------------------------------------- what to do with it
    def report(self):
        text = self.fc.describe(self.robot, self.q, self.has_mass)
        motion_ui.tell(f"Robot Position: {self.tool.Label}\n\n{text}" + (f"\n\nNo loads: {self.why}" if self.why else ""))

    def add_move(self):
        from .motion_core import MotionError
        doc, r = self.sim.Document, self.robot
        moves = [e for e in motion_doc.elements(self.sim) if motion_doc.kind_of(e) == "RobotMove" and e.Active]
        shown = self.fc.to_shown(r, self.q)
        self.show_design()                                   # moves are planned from the pose the assembly is drawn in
        doc.openTransaction("Robot Move")
        try:
            begin = 0.0
            if moves:
                _r, planned = self.fc.plan(self.tool, moves, self.reading)
                begin = max(e.Begin + m.time[-1] for e, m in planned)
            move = motion_doc.create_element(
                self.sim, "RobotMove", f"Move {len(moves) + 1}", Motion=self.motion.currentText(), Begin=begin,
                Orientation="Free" if self.point_only.isChecked() else "Turns Evenly", Duration=self.duration.value(),
                Target=", ".join(f"{0.0 if abs(v) < 5e-10 else v:.10g}" for v in shown))
            _r, planned = self.fc.plan(self.tool, [*moves, move], self.reading)
        except MotionError as e:
            doc.abortTransaction()
            self.say(str(e))
            self.go(self.q, target=False)
            return None
        end = move.Begin + planned[-1][1].time[-1]
        if self.sim.Duration < end or not moves:
            self.sim.Duration = end
        doc.commitTransaction()
        self.go(self.q, target=False)
        self.say(f"{move.Label}: {move.Motion}, {move.Begin:.4g} to {end:.4g} s. The Solution takes "
                 f"{self.sim.Duration:.4g} s." + (f"\n{planned[-1][1].note}" if planned[-1][1].note else ""))
        self.last = planned[-1][1]
        return move

    def show_design(self):
        motion_doc.show(self.sim, self.reading, self.robot.pose(np.zeros(self.robot.n)))

    def _end(self):
        from . import motion_panels
        self.is_open = False
        try:
            motion_panels.show_markers(self.hidden)
            motion_doc.leave(self.sim, self.reading)
        finally:
            Gui.Control.closeDialog()
        return True

    def accept(self):
        return self._end()

    def reject(self):
        return self._end()


# ------------------------------------------------------------------ commands
def position():
    found = _tool("Robot Position")
    panel = found and motion_ui.attempt("Robot Position", lambda: PositionPanel(*found))
    if panel:
        motion_ui.show(panel)
    return panel


def moves():
    """What the taught moves ask of the joints, without solving."""
    from . import robot_fc
    title = "Check Moves"
    found = _tool(title)
    if not found:
        return
    sim, tool = found

    def action():
        reading = motion_doc.read(sim)
        planned = getattr(reading, "moves", None)
        if not planned:
            return f"{sim.Label} has no Robot Move. Teach one with Robotics > Robot Position > Add Move."
        text = []
        for e, motion in planned:
            text.append(f"{e.Label}: {e.Motion}, {e.Begin:.4g} to {e.Begin + motion.time[-1]:.4g} s\n{motion.report()}")
            if e.Motion == "Straight Line":
                text[-1] += f"\nLargest distance of the tool from its line: {motion.deviation * 1e6:.3g} micrometres"
        free = robot_fc.robot(tool, reading).locked
        return "\n\n".join(text) + (f"\n\nTaken as locked in these torques: {', '.join(free)}" if free else "")
    text = motion_ui.attempt(title, action)
    if text:
        motion_ui.tell(f"{title}: {sim.Label}\n\n{text}")


def workspace():
    from . import robot_fc
    title = "Workspace"
    found = _tool(title)
    if not found:
        return None
    sim = found[0]
    motion_doc.restore(sim)
    doc = sim.Document
    doc.openTransaction(title)
    made = motion_ui.attempt(title, lambda: robot_fc.workspace(sim))
    if made is None:
        doc.abortTransaction()
        return None
    doc.commitTransaction()
    motion_ui.tell(f"{made[0].Label}\n\n{made[1]}")
    return made[0]


def export_urdf():
    from . import robot_fc
    title = "Export URDF"

    def action():
        sim = motion_ui.current(quiet=True)
        reading = motion_doc.read(sim) if sim else motion_fc.read(motion_fc.find_assembly())
        tools = [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == "Robot" and e.Active] if sim else []
        return reading, tools[0] if len(tools) == 1 else None
    found = motion_ui.attempt(title, action)
    path = found and motion_ui.ask_file(title, f"{found[0].asm.Label}.urdf", "Robot description (*.urdf)")
    if path:
        text = motion_ui.attempt(title, lambda: robot_fc.export_urdf(found[0], path, found[1]))
        if text:
            motion_ui.tell(text)


Command = motion_ui.Command
COMMANDS = {
    "NXStyle_RobotTool": Command(
        "Robot Tool", "Which point of an arm is positioned, the direction it works in, and how fast the joints may turn",
        "robot_tool", lambda: motion_ui.new_element("Robot"), "idle"),
    "NXStyle_RobotPosition": Command(
        "Robot Position", "Move the arm by its joints, or by its tool with inverse kinematics; see every solution, "
        "singular positions and holding torques; teach moves", "robot_position", position, "idle"),
    "NXStyle_RobotMoves": Command(
        "Check Moves", "Speeds and torques of the taught moves, and how near they come to a singular position",
        "robot_move", moves, "idle"),
    "NXStyle_RobotWorkspace": Command(
        "Workspace", "The space the arm's tool can reach, as points", "robot_workspace", workspace, "idle"),
    "NXStyle_RobotExportUrdf": Command(
        "Export URDF", "Write the assembly as a URDF robot description with masses, inertias and meshes, for ROS, "
        "MuJoCo and others", "robot_urdf", export_urdf, "idle"),
}
