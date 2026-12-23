# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's dialogs: a Solution and its elements, the animation, and the graphs."""

import os

import FreeCAD as App
import FreeCADGui as Gui

from . import config, motion_doc, motion_fc
from .qt import Qt, QtCore, QtWidgets


# --------------------------------------------------------------------------
# In the tree
# --------------------------------------------------------------------------
class _View:
    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        self.vobj = vobj

    def updateData(self, obj, prop):
        pass

    def onChanged(self, vobj, prop):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def setEdit(self, vobj, mode=0):
        if mode:
            return None
        edit(vobj.Object)
        return False                                         # the dialog is ours, not FreeCAD's edit mode

    def unsetEdit(self, vobj, mode=0):
        return None

    def doubleClicked(self, vobj):
        edit(vobj.Object)
        return True


class SimulationView(_View):
    def getIcon(self):
        return config.resource("icons", "motion_solution.svg")

    def onDelete(self, vobj, subelements):
        """Its elements go with it; the parts go back first."""
        sim = vobj.Object
        try:
            motion_doc.restore(sim)
        except Exception as e:
            App.Console.PrintWarning(f"Motion: {e}\n")
        for e in motion_doc.elements(sim):
            sim.Document.removeObject(e.Name)
        return True


ICONS = {"Link": "link", "Driver": "driver", "JointProperties": "friction", "Spring": "spring", "Force": "force",
         "Torque": "torque", "Robot": "robot_tool", "RobotMove": "robot_move", "LengthTolerance": "length_tolerance",
         "JointTolerance": "joint_tolerance", "Accuracy": "accuracy", "DesignVariable": "variable", "DesignGoal": "goal",
         "DCMotor": "dc_motor", "Stepper": "stepper", "Servo": "servo", "Sensor": "sensor"}


class ElementView(_View):
    def getIcon(self):
        kind = motion_doc.kind_of(self.vobj.Object) if hasattr(self, "vobj") else "Link"
        return config.resource("icons", f"motion_{ICONS.get(kind, 'link')}.svg")


def edit(o):
    if Gui.Control.activeDialog():
        return
    if motion_doc.is_simulation(o):
        Gui.Control.showDialog(SolutionPanel(o.Assembly, o))
    elif motion_doc.kind_of(o):
        Gui.Control.showDialog(ElementPanel(motion_doc.simulation_of(o), motion_doc.kind_of(o), o))


# --------------------------------------------------------------------------
# Dialogs
# --------------------------------------------------------------------------
def spin(value=0.0, decimals=6, low=-1e12, high=1e12, name=""):
    """A number field that shows no more digits than it needs."""
    s = NumberField()
    s.setDecimals(decimals)
    s.setRange(low, high)
    s.setValue(value)
    s.setObjectName(name)
    s.setStepType(QtWidgets.QAbstractSpinBox.AdaptiveDecimalStepType)
    return s


class NumberField(QtWidgets.QDoubleSpinBox):
    def textFromValue(self, value):
        text = self.locale().toString(value, "f", self.decimals())
        point = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(point) if point in text else text


class SolutionPanel:
    """Time, steps, gravity and accuracy of a Solution."""

    def __init__(self, asm, sim=None):
        self.asm, self.sim = asm, sim
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Solution")
        lay = QtWidgets.QFormLayout(self.form)
        self.name = QtWidgets.QLineEdit(sim.Label if sim else "Solution")
        self.name.setObjectName("solutionName")
        self.duration = spin(sim.Duration if sim else 1.0, 6, 1e-6, 1e6, "duration")
        self.duration.setSuffix(" s")
        self.steps = QtWidgets.QSpinBox()
        self.steps.setObjectName("steps")
        self.steps.setRange(1, 100000)
        self.steps.setValue(sim.Steps if sim else 100)
        g = sim.Gravity if sim else App.Vector(0, 0, -9.80665)
        self.gravity = [spin(v, 6, -1e4, 1e4, f"gravity{n}") for v, n in zip(g, "XYZ")]
        for s in self.gravity:
            s.setSuffix(" m/s²")
        self.tolerance = QtWidgets.QComboBox()
        self.tolerance.setObjectName("tolerance")
        self.tolerance.setEditable(True)
        self.tolerance.addItems(["1e-6", "1e-8", "1e-10"])
        self.tolerance.setCurrentText(f"{sim.Tolerance if sim else 1e-8:g}")
        self.model = QtWidgets.QLineEdit(sim.ModelFile if sim else "")
        self.model.setObjectName("modelFile")
        self.model.setPlaceholderText("The assembly's own model")
        self.model.setToolTip("An edited copy of the exported Modelica model, solved in place of the generated one")
        browse = QtWidgets.QToolButton()
        browse.setText("...")
        browse.clicked.connect(self.choose)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.model)
        row.addWidget(browse)
        lay.addRow("Name", self.name)
        lay.addRow("Time", self.duration)
        lay.addRow("Steps", self.steps)
        for s, n in zip(self.gravity, "XYZ"):
            lay.addRow(f"Gravity {n}", s)
        lay.addRow("Tolerance", self.tolerance)
        lay.addRow("Edited model", row)

    def choose(self):
        path, _f = QtWidgets.QFileDialog.getOpenFileName(self.form, "Edited Modelica Model", "", "Modelica (*.mo)")
        if path:
            self.model.setText(path)

    def accept(self):
        try:
            tolerance = float(self.tolerance.currentText().replace(",", "."))
        except ValueError:
            self.tolerance.setFocus()
            return False
        doc = self.asm.Document
        doc.openTransaction("Solution")
        sim = self.sim or motion_doc.create_simulation(self.asm)
        sim.Label = self.name.text().strip() or "Solution"
        sim.Duration, sim.Steps, sim.Tolerance = self.duration.value(), self.steps.value(), tolerance
        sim.Gravity, sim.ModelFile = App.Vector(*(s.value() for s in self.gravity)), self.model.text().strip()
        doc.commitTransaction()
        self.result = sim
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


def picked(reading):
    """What the selection says about the assembly: (parts, joints, points, directions), the last two in the
    assembly's coordinates."""
    import Part
    parts, joints, points, directions = [], [], [], []
    known = {c.obj.Name: c.obj for c in reading.parts}
    back = reading.home.inverse()
    for s in Gui.Selection.getSelectionEx("", 0):
        for sub in s.SubElementNames or ("",):
            chain = [s.Object]
            names = sub.split(".")
            for k in range(1, len(names)):
                o = s.Object.getSubObject(".".join(names[:k]) + ".", retType=1)
                if o is not None:
                    chain.append(o)
            for o in chain:
                if o.Name in known and known[o.Name] not in parts:
                    parts.append(known[o.Name])
                if o.Name in reading.joint_of and o not in joints:
                    joints.append(o)
            if not names[-1]:
                continue
            try:
                shape = Part.getShape(s.Object, sub, needSubElement=True, transform=True)
            except Exception:
                continue
            point = direction = None
            if shape.ShapeType == "Vertex":
                point = shape.Point
            elif shape.ShapeType == "Edge":
                curve = shape.Curve
                if hasattr(curve, "Center"):
                    point, direction = curve.Center, curve.Axis
                elif hasattr(curve, "Direction"):
                    point, direction = shape.CenterOfMass, curve.Direction
            elif shape.ShapeType == "Face":
                surface = shape.Surface
                if hasattr(surface, "Axis"):
                    direction = surface.Axis
                    point = shape.CenterOfMass if surface.TypeId == "Part::GeomPlane" else surface.Center
                    if surface.TypeId == "Part::GeomPlane":
                        direction = shape.normalAt(*surface.parameter(shape.CenterOfMass))
            if point is not None:
                points.append(back.multVec(point))
            if direction is not None:
                directions.append(back.Rotation.multVec(direction))
    return parts, joints, points, directions


class ElementPanel:
    """The dialog of a driver, load or mass, made from motion_doc.ELEMENTS."""

    def __init__(self, sim, kind, obj=None):
        self.sim, self.kind, self.obj = sim, kind, obj
        motion_doc.to_design(sim)                            # parts may have been left in a position of a result
        self.reading = motion_fc.read(sim.Assembly, masses=False)
        title, tip, self.fields = motion_doc.ELEMENTS[kind]
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(title)
        self.lay = lay = QtWidgets.QFormLayout(self.form)
        about = QtWidgets.QLabel(tip)
        about.setWordWrap(True)
        lay.addRow(about)
        self.widgets, self.rows, self.units = {}, {}, {}
        for f in self.fields:
            w = self._widget(f)
            self.widgets[f.name] = w
            box = w if isinstance(w, QtWidgets.QWidget) else self._row(f, w)
            label = QtWidgets.QLabel(f.label)
            if f.tip:
                box.setToolTip(f.tip)
                label.setToolTip(f.tip)
            lay.addRow(label, box)
            self.rows[f.name] = (label, box)
        self.name = QtWidgets.QLineEdit(obj.Label if obj else "")
        self.name.setObjectName("elementName")
        self.name.setPlaceholderText("Automatic")
        lay.addRow("Name", self.name)
        self.message = QtWidgets.QLabel()
        self.message.setObjectName("elementMessage")
        self.message.setWordWrap(True)
        lay.addRow(self.message)
        if obj is None:
            self.preselect()
        for f in self.fields:
            w = self.widgets[f.name]
            if isinstance(w, QtWidgets.QComboBox):
                w.currentIndexChanged.connect(self.arrange)
                if f.kind in ("parameter", "result"):
                    w.editTextChanged.connect(self.arrange)
                if f.kind == "parameter":
                    w.currentIndexChanged.connect(self.around)
            elif isinstance(w, QtWidgets.QCheckBox):
                w.toggled.connect(self.arrange)
        self.arrange()

    def _widget(self, f):
        value = getattr(self.obj, f.name) if self.obj else f.default
        if f.kind in ("parameter", "result"):
            w = self._search(self.offers(f), value or "")
        elif f.kind in ("joint", "part", "any part", "choice"):
            w = QtWidgets.QComboBox()
            if f.kind == "choice":
                w.addItems(f.choices)
                w.setCurrentText(str(value or f.choices[0]))
            else:
                if f.kind == "any part":
                    w.addItem("All that move", "")
                for o in self.choices(f):
                    w.addItem(o.Label, o.Name)
                w.setCurrentIndex(w.findData(value.Name) if value is not None else (0 if w.count() else -1))
        elif f.kind == "yes":
            w = QtWidgets.QCheckBox()
            w.setChecked(bool(value))
        elif f.kind == "text":
            w = QtWidgets.QLineEdit(value or "")
        elif f.kind == "vector":
            v = tuple(value) if value is not None else (0, 0, 0)
            w = [spin(x, 6, name=f"{f.name}{n}") for x, n in zip(v, "XYZ")]
            return w
        else:
            w = spin(value or 0.0)
        w.setObjectName(f.name)
        return w

    def _search(self, offers, value):
        """A list of [(text, value)] that finds what is typed in it."""
        w = QtWidgets.QComboBox()
        w.setEditable(True)
        w.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        w.setMinimumContentsLength(18)
        w.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for text, data in offers:
            w.addItem(text, data)
        w.completer().setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
        w.completer().setFilterMode(Qt.MatchContains)
        w.setCurrentIndex(w.findData(value))
        if w.currentIndex() < 0:
            w.setEditText(value)
        return w

    def offers(self, f):
        from . import optimize_fc
        if f.kind == "result":
            return [(f"{title} [{unit}]", title) for title, unit in optimize_fc.quantities(motion_doc.read(self.sim))]
        return [(f"{p.label} = {p.value:g} {p.unit}".rstrip(), p.path) for p in optimize_fc.parameters(self.sim.Document)]

    def parameter(self):
        """The optimize_fc.Parameter that is chosen, or None."""
        from . import optimize_fc
        from .motion_core import MotionError
        try:
            return optimize_fc.Parameter(self.sim.Document, self.value(next(f for f in self.fields if f.kind == "parameter")))
        except MotionError:
            return None

    def around(self, *_args):
        """Limits to begin with, around the parameter's value."""
        p = self.parameter()
        if p is not None:
            low, high = sorted((0.5 * p.value, 1.5 * p.value))
            self.widgets["Lower"].setValue(low)
            self.widgets["Upper"].setValue(high if high > low else 1.0)

    def unit(self, f, slides):
        if isinstance(f.unit, tuple):
            return f.unit[1 if slides else 0]
        if f.unit == "@parameter":
            p = self.parameter()
            return p.unit if p else ""
        if f.unit == "@goal":
            if self.widgets["Quantity"].currentText() == "Motion Result":
                w = self.widgets["Result"]
                k = w.findText(w.currentText())
                return w.itemText(k).rpartition("[")[2].rstrip("]") if k >= 0 else ""
            return {"Mass": "kg", "Volume": "mm³", "Space of the Motion": "mm³"}.get(self.widgets["Quantity"].currentText(), "mm")
        return f.unit

    def _row(self, f, spins):
        box = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        for s in spins:
            s.setMinimumWidth(56)
            lay.addWidget(s)
        if f.name in ("Point", "Point2", "Direction", "Side"):
            pick = QtWidgets.QToolButton()
            pick.setObjectName(f"pick{f.name}")
            pick.setText("Pick")
            pick.setToolTip("From the selected " + ("face or edge" if f.name in ("Direction", "Side") else
                                                    "vertex, circular edge or face"))
            pick.clicked.connect(lambda: self.pick(f.name))
            lay.addWidget(pick)
        return box

    def choices(self, f):
        r = self.reading
        if f.kind in ("part", "any part"):
            fixed = self.kind == "Spring" or f.kind == "any part"
            return [c.obj for c in r.parts if fixed or r.link_of[c.obj.Name] != 0]
        doc = self.sim.Document
        return [doc.getObject(n) for n, i in r.joint_of.items() if doc.getObject(n) is not None
                and motion_doc.row_of(r.mechanism.joints[i].kind, "Automatic")]

    def preselect(self):
        parts, joints, points, directions = picked(self.reading)
        ends, pins = iter(parts), iter(joints)
        for f in self.fields:
            w = self.widgets[f.name]
            if f.kind == "part":
                o = next(ends, None)
                if o is not None and w.findData(o.Name) >= 0:
                    w.setCurrentIndex(w.findData(o.Name))
            elif f.kind == "joint":
                o = next(pins, None)
                if o is not None and w.findData(o.Name) >= 0:
                    w.setCurrentIndex(w.findData(o.Name))
        if joints and "Quantity" in self.widgets:
            self.widgets["Quantity"].setCurrentText("Joint")
        for name, found in (("Point", points[:1]), ("Point2", points[1:2]), ("Direction", directions[:1]),
                            ("Side", directions[1:2])):
            if name in self.widgets and found:
                self.set_vector(name, found[0])
        if parts and not joints and "Attach" in self.widgets:
            w = self.widgets["Attach"]
            w.setCurrentIndex(max(w.findText("Two Points"), w.findText("Part")))

    def set_vector(self, name, v):
        for s, x in zip(self.widgets[name], v):
            s.setValue(x)

    def pick(self, name):
        parts, _joints, points, directions = picked(self.reading)
        found = directions if name in ("Direction", "Side") else points
        if not found:
            self.message.setText("Select a face, an edge or a vertex of a part first, then Pick.")
            return
        self.message.setText("")
        self.set_vector(name, found[-1])
        partner = {"Point": "Part", "Point2": "Part2"}.get(name)
        if partner and parts:
            w = self.widgets[partner]
            if w.findData(parts[-1].Name) >= 0:
                w.setCurrentIndex(w.findData(parts[-1].Name))

    def value(self, f):
        w = self.widgets[f.name]
        if f.kind in ("parameter", "result"):
            k = w.findText(w.currentText())
            return w.itemData(k) if k >= 0 else w.currentText().strip()
        if f.kind in ("joint", "part", "any part"):
            return self.sim.Document.getObject(w.currentData()) if w.currentData() else None
        if f.kind == "choice":
            return w.currentText()
        if f.kind == "yes":
            return w.isChecked()
        if f.kind == "text":
            return w.text().strip()
        if f.kind == "vector":
            return App.Vector(*(s.value() for s in w))
        return w.value()

    def shown(self, f):
        if f.when is None:
            return True
        other = next(x for x in self.fields if x.name == f.when[0])
        return self.shown(other) and self.value(other) in f.when[1]

    def slides(self):
        """Whether the element acts along a sliding motion (mm) rather than a turning one (degrees)."""
        quantity = self.widgets.get("Quantity")
        if quantity is not None and quantity.currentText() == "Point":
            return True
        attach = self.widgets.get("Attach")
        if attach is not None and attach.currentText() != "Joint":
            return self.kind == "Spring"
        w = self.widgets.get("Joint")
        if w is None or not w.currentData():
            return self.kind == "Force"
        joint = self.reading.mechanism.joints[self.reading.joint_of[w.currentData()]]
        along = self.widgets["Along"].currentText() if "Along" in self.widgets else "Automatic"
        return motion_doc.row_of(joint.kind, along) == "tz"

    def arrange(self, *_args):
        """Show the fields that count, in the units of the joint."""
        slides = self.slides()
        cylindrical = False
        w = self.widgets.get("Joint")
        if w is not None and w.currentData():
            joint = self.reading.mechanism.joints[self.reading.joint_of[w.currentData()]]
            cylindrical = joint.kind == "cylindrical"
        for f in self.fields:
            label, box = self.rows[f.name]
            show = self.shown(f) and (f.name != "Along" or cylindrical)
            label.setVisible(show)
            box.setVisible(show)
            unit = self.unit(f, slides)
            field = self.widgets[f.name]
            if isinstance(field, NumberField):
                field.setSuffix(f" {unit}" if unit else "")
            else:
                label.setText(f.label + (f" ({unit})" if unit else ""))

    def accept(self):
        from .motion_core import MotionError
        doc = self.sim.Document
        doc.openTransaction(motion_doc.ELEMENTS[self.kind][0])
        values = {f.name: self.value(f) for f in self.fields}
        if values.get("Along") and not self.rows["Along"][1].isVisibleTo(self.form):
            values["Along"] = "Automatic"
        o = self.obj
        if o is None:
            o = motion_doc.create_element(self.sim, self.kind, self.name.text().strip(), **values)
        else:
            for name, value in values.items():
                setattr(o, name, value)
            o.Label = self.name.text().strip() or o.Label
        try:                                                 # what cannot be solved is said here, not at Solve
            motion_doc.validate(o, self.reading)
        except MotionError as e:
            doc.abortTransaction()
            self.message.setText(str(e))
            return False
        doc.commitTransaction()
        self.result = o
        Gui.Control.closeDialog()
        Gui.Selection.clearSelection()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


# --------------------------------------------------------------------------
# Animation
# --------------------------------------------------------------------------
def hide_markers(asm):
    """Hide FreeCAD's joint markers, which do not move along; the ones that were visible."""
    hidden = [j.ViewObject for group in motion_fc.joint_objects(asm) for j in group if j.ViewObject.Visibility]
    for v in hidden:
        v.Visibility = False
    return hidden


def show_markers(hidden):
    for v in hidden:
        try:
            v.Visibility = True
        except ReferenceError:                               # the joint was deleted meanwhile
            continue


class AnimationPanel:
    """Plays a result on the assembly. Closing puts the parts back, unless they are to stay."""

    def __init__(self, sim, result):
        self.sim, self.result = sim, result
        self.solution = result.solution
        self.frame = 0
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Animation")
        lay = QtWidgets.QVBoxLayout(self.form)
        self.label = QtWidgets.QLabel()
        self.label.setObjectName("animationTime")
        self.slider = QtWidgets.QSlider(Qt.Horizontal)
        self.slider.setObjectName("animationSlider")
        self.slider.setRange(0, len(self.solution) - 1)
        row = QtWidgets.QHBoxLayout()
        self.play = QtWidgets.QPushButton("Play")
        self.play.setObjectName("animationPlay")
        self.play.setCheckable(True)
        self.loop = QtWidgets.QCheckBox("Loop")
        self.loop.setObjectName("animationLoop")
        self.speed = spin(1.0, 4, 0.0001, 1000, "animationSpeed")
        self.speed.setPrefix("Speed ")
        self.speed.setSuffix(" ×")
        self.speed.setToolTip("1 shows the motion as fast as it is")
        for w in (self.play, self.loop, self.speed):
            row.addWidget(w)
        self.keep = QtWidgets.QCheckBox("Leave the parts here when closing")
        self.keep.setObjectName("animationKeep")
        self.keep.setToolTip("To measure or check clearance in this position; Restore Design Position brings them back")
        lay.addWidget(self.label)
        lay.addWidget(self.slider)
        lay.addLayout(row)
        lay.addWidget(self.keep)
        self.timer = QtCore.QTimer(self.form)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.clock = QtCore.QElapsedTimer()
        self.slider.valueChanged.connect(self.show)
        self.play.toggled.connect(self._toggle)
        self.hidden = hide_markers(sim.Assembly)
        self.show(0)
        self.is_open = True

    def getStandardButtons(self):
        close = QtWidgets.QDialogButtonBox.Close
        return int(getattr(close, "value", close))           # PySide6's flags are enums

    def show(self, k):
        self.frame = int(k)
        if self.slider.value() != self.frame:
            self.slider.blockSignals(True)
            self.slider.setValue(self.frame)
            self.slider.blockSignals(False)
        if not motion_doc.show(self.sim, self.result.reading, self.solution.pose(self.frame)):
            self.timer.stop()                                # the Solution or its document is gone
            return
        self.label.setText(f"Time {self.solution.time[self.frame]:.4g} s of {self.solution.time[-1]:.4g} s")

    def redraw(self):
        self.show(self.frame)

    def _toggle(self, on):
        self.play.setText("Pause" if on else "Play")
        if on:
            if self.frame >= len(self.solution) - 1:
                self.show(0)
            self._from = float(self.solution.time[self.frame])
            self.clock.start()
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self):
        import numpy as np
        t = self._from + self.clock.elapsed() / 1000 * self.speed.value()
        last = float(self.solution.time[-1])
        if t >= last:
            if self.loop.isChecked():
                self._from = 0.0
                self.clock.start()
                t = 0.0
            else:
                self.show(len(self.solution) - 1)
                self.play.setChecked(False)
                return
        self.show(int(np.searchsorted(self.solution.time, t + 1e-12, "right")) - 1)

    def _end(self):
        self.is_open = False
        self.timer.stop()
        try:
            show_markers(self.hidden)
            if not (self.keep.isChecked() and motion_doc.show(self.sim, self.result.reading,
                                                              self.solution.pose(self.frame), settle=True)):
                motion_doc.leave(self.sim, self.result.reading)
        finally:
            Gui.Control.closeDialog()
        return True

    def accept(self):
        return self._end()

    def reject(self):
        return self._end()


# --------------------------------------------------------------------------
# Graphs
# --------------------------------------------------------------------------
def figure_canvas():
    """Matplotlib's canvas for the Qt FreeCAD runs on."""
    import matplotlib
    from matplotlib.figure import Figure
    if "PySide6" not in __import__("sys").modules:           # FreeCAD 1.0
        os.environ.setdefault("QT_API", "pyside2")
    if matplotlib.get_backend().lower() not in ("qtagg", "qt5agg"):
        matplotlib.use("QtAgg", force=True)
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
    return Figure, FigureCanvasQTAgg, NavigationToolbar2QT


class GraphWindow(QtWidgets.QDialog):
    """Quantities over time (NX's XY result). One set of axes per unit."""

    def __init__(self, title, table, chosen=(), notes=()):
        super().__init__(Gui.getMainWindow())
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setObjectName("NXMotionGraph")
        self.setWindowTitle(f"Graph: {title}")
        self.resize(980, 600)
        Figure, Canvas, Toolbar = figure_canvas()
        self.table = table
        self.time = table[0][2]
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("graphQuantities")
        self.find = QtWidgets.QLineEdit()
        self.find.setObjectName("graphFind")
        self.find.setPlaceholderText("Find a quantity")
        for title_, unit, _v in table[1:]:
            item = QtWidgets.QListWidgetItem(f"{title_} [{unit}]", self.list)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if title_ in chosen else Qt.Unchecked)
        self.figure = Figure(layout="constrained")
        self.canvas = Canvas(self.figure)
        side = QtWidgets.QVBoxLayout()
        side.addWidget(self.find)
        side.addWidget(self.list, 1)
        if notes:
            note = QtWidgets.QLabel("Not shown, because rigid bodies cannot say how redundant joints share it: "
                                    + "; ".join(notes))
            note.setWordWrap(True)
            side.addWidget(note)
        view = QtWidgets.QVBoxLayout()
        view.addWidget(Toolbar(self.canvas, self))
        view.addWidget(self.canvas, 1)
        lay = QtWidgets.QHBoxLayout(self)
        lay.addLayout(side, 1)
        lay.addLayout(view, 3)
        self.list.itemChanged.connect(self.draw)
        self.find.textChanged.connect(self._filter)
        self.draw()

    def _filter(self, text):
        words = text.lower().split()
        for k in range(self.list.count()):
            item = self.list.item(k)
            item.setHidden(not all(w in item.text().lower() for w in words))

    def choose(self, titles):
        """Tick exactly these quantities."""
        self.list.blockSignals(True)
        for k in range(self.list.count()):
            self.list.item(k).setCheckState(Qt.Checked if self.table[k + 1][0] in titles else Qt.Unchecked)
        self.list.blockSignals(False)
        self.draw()

    def chosen(self):
        return [self.table[k + 1] for k in range(self.list.count()) if self.list.item(k).checkState() == Qt.Checked]

    def draw(self, *_args):
        self.figure.clear()
        units = {}
        for title, unit, values in self.chosen():
            units.setdefault(unit, []).append((title, values))
        axes = None
        for k, (unit, curves) in enumerate(units.items()):
            axes = self.figure.add_subplot(len(units), 1, k + 1, sharex=axes)
            for title, values in curves:
                axes.plot(self.time, values, label=title, linewidth=1.6)
            axes.set_ylabel(unit)
            axes.grid(True, alpha=0.3)
            axes.margins(x=0)
            axes.legend(loc="best", fontsize="small")
            if k + 1 < len(units):
                axes.tick_params(labelbottom=False)
        if axes is not None:
            axes.set_xlabel("Time [s]")
        self.canvas.draw_idle()
