# SPDX-License-Identifier: LGPL-2.1-or-later
"""The dialogs of Mirror Assembly, Replace Component and Replace Reference Set, and Show Degrees of Freedom.

The dialogs are sessions like the modelling ones (command, then select; preview; one undo step), only what they make
is not one feature: every preview takes the last one back and does the whole command again (assembly_tools).
"""

import math
import os

import FreeCAD as App
import FreeCADGui as Gui

from . import assembly_host as host
from . import assembly_tools as tools
from . import icon_theme
from .direct_ui import DirectPanel, Field, Step
from .feature_ui import FeatureCommand, FeaturePanel, Pick, resolve_pick, start_panel
from .qt import QtCore, QtWidgets

ANY = ("component",)


class OperationPanel(DirectPanel):
    """A session whose result is what perform() does to the assembly."""

    ASSEMBLY = True             # refuses to start without one
    OBSERVE = (0,)

    def __init__(self, feature=None, initial=None, context=None):
        doc = App.ActiveDocument
        self.asm = host.active_assembly(doc) if doc is not None else None
        self.done = False       # something of this session's transaction is in the document
        self.notes = []
        self.finishing = False
        super().__init__(feature=feature, initial=initial, context=context)

    def perform(self, params):
        """Change the assembly; (objects made, remarks)."""
        raise NotImplementedError

    # ------------------------------------------------------------ picks: whole components
    def component_step(self, key):
        return self.steps[key].kinds == ANY

    def _translate(self, key, pick):
        if key is None or not self.component_step(key) or pick is None:
            return pick
        if self.asm is None:
            return pick
        top = self.doc.getObject(pick.top)
        comp, _rest = tools.component_of(self.asm, top, pick.sub)
        if comp is None:
            comp, _rest = tools.component_of(self.asm, pick.leaf)
        if comp is None:
            return pick
        return Pick(self.doc.Name, comp.Name, "", comp, "", "component", None, comp.Label)

    def _on_base(self, pick):
        return self._translate(self.active, pick)

    def _route(self, pick):
        if self.active is None or pick is None:
            return self.active
        if self._verdict_for(self.active, self._translate(self.active, pick))[0]:
            return self.active
        return next((k for k, spec in self.specs.items() if k != self.active and self.used(k)
                     and len(self.picks[k]) < spec.minimum and self._verdict_for(k, self._translate(k, pick))[0]),
                    self.active)

    def _distribute(self, picks):
        for pick in picks or []:
            for key in self.specs:
                mine = self._translate(key, pick)
                if self.used(key) and self._verdict_for(key, mine)[0]:
                    if not any(p.key == mine.key for p in self.picks[key]):
                        self.picks[key].append(mine)
                    break

    def _verdict_for(self, key, pick):
        if not self.used(key):
            return False, f"{self.NAME} takes no {self.steps[key].label} here"
        if self.component_step(key):
            if pick.kind != "component":
                return False, f"{pick.label} is not a component of {self.asm.Label if self.asm else 'an assembly'}"
            if pick.leaf.Name in self.created:
                return False, f"{pick.label} is made by this {self.NAME}"
            most = self.specs[key].maximum
            if most is not None and len(self.picks[key]) >= most and not any(p.key == pick.key for p in self.picks[key]):
                return False, f"{self.steps[key].label} takes at most {most}"
            return True, ""
        spec = self.specs[key]
        if pick.kind not in spec.kinds:
            return FeaturePanel._verdict_for(self, key, pick)
        if spec.maximum is not None and len(self.picks[key]) >= spec.maximum \
                and not any(p.key == pick.key for p in self.picks[key]):
            return False, f"{spec.label} takes at most {spec.maximum}"
        return True, ""

    @property
    def created(self):
        return getattr(self, "_created", ())

    # ------------------------------------------------------------ the session
    def base(self):
        return None

    def preview_base(self):
        return None

    def _rewind(self):
        """Take the last preview back."""
        if self.done and self._own_transaction():
            App.closeActiveTransaction(True)
            App.setActiveTransaction(self.name, True)
            self.transaction = App.getActiveTransaction()
            self.doc.recompute()
        self.done, self._created, self.feature_name = False, (), None

    def _unbuild(self):
        self._rewind()

    def _build(self, params):
        self._rewind()
        if not (params.get("preview", True) or self.finishing):
            return
        self.done = True
        try:
            made, notes = self.perform(params)
            self.doc.recompute()
        except ValueError as e:
            self.error = str(e)
            self._rewind()
            return
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self._rewind()
            return
        self.warnings = list(notes)
        self._created = tuple(o.Name for o in made or ())
        self.feature_name = self._created[0] if self._created else None

    def accept(self):
        self.finishing = True
        try:
            return super().accept()
        finally:
            self.finishing = False

    def apply(self):
        self.finishing = True
        try:
            ok = super().apply()
        finally:
            self.finishing = False
        return ok

    def _commit(self):
        ok = super()._commit()
        self.done, self._created = False, ()
        return ok

    def extra_problems(self, params, picks):
        return ["open or create an assembly first"] if self.asm is None and self.ASSEMBLY else []


def _component_step(key="components", label="Select Component", section="Component", maximum=None, cue=""):
    return Step(key, key, label, ANY, section, 1, maximum, cue=cue or "Select component")


class MirrorAssemblyPanel(OperationPanel):
    NAME = "Mirror Assembly"
    TYPES = (("Reuse and Reposition", "reuse"), ("Associative Mirror", "associative"))
    STEPS = (_component_step(section="Components to Mirror", cue="Select components to mirror"),
             Step("plane", "plane", "Select Plane", ("face", "datum"), "Mirror Plane", 1, 1,
                  hint="A planar face or a datum plane", cue="Select mirror plane"))
    FIELDS = (Field("Plane", "Plane", "choice", "picked", "Mirror Plane",
                    options=(("Selected face or datum", "picked"), ("YZ of the assembly", "X"),
                             ("XZ of the assembly", "Y"), ("XY of the assembly", "Z"))),
              Field("Axis", "Symmetric Across", "choice", "", "Reposition",
                    options=(("Found from the part", ""), ("Its X", "X"), ("Its Y", "Y"), ("Its Z", "Z")),
                    tip="A part used again must be symmetric itself; across which of its own directions"))
    ONLY = {"Axis": ("Reuse and Reposition",)}
    NORMALS = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0), "Z": App.Vector(0, 0, 1)}

    def used(self, name):
        if name == "plane" and "Plane" in getattr(self, "fields", {}):
            return self.fields["Plane"].currentData() == "picked"
        return super().used(name)

    def load(self, params):
        super().load(params)
        self._show_type()

    def _chosen(self):
        self._show_type()
        if not self.used("plane"):
            self.picks["plane"] = []
        super()._chosen()

    def perform(self, params):
        if params["Plane"] == "picked":
            p = self.picks["plane"][0]
            comp, rest = tools.component_of(self.asm, self.doc.getObject(p.top), p.sub)
            plane = (comp, rest) if comp is not None else (p.leaf, p.element)
            point, normal = tools.plane_in(self.asm, *plane)
        else:
            plane, point, normal = None, App.Vector(), self.NORMALS[params["Plane"]]
        return tools.mirror(self.doc, self.asm, [p.leaf for p in self.picks["components"]], point, normal,
                            dict(self.TYPES)[self.kind], params["Axis"] or None, plane)


class ReplaceComponentPanel(OperationPanel):
    NAME = "Replace Component"
    TYPES = (("Replace Component", None),)
    STEPS = (_component_step(section="Components to Replace", cue="Select components to replace"),)
    FIELDS = (Field("Part", "Loaded Parts", "choice", None, "Replacement Part"),
              Field("Joints", "Maintain Relationships", "flag", True, "Settings of the Replacement",
                    tip="The new part takes over the constraints; off: they are deleted"),
              Field("All", "Replace All Occurrences", "flag", False, "Settings of the Replacement",
                    tip="Every component of the assembly that shows the same part"))
    APPLY_CLEARS = None

    def build_form(self, dlg):
        super().build_form(dlg)
        self.browse = QtWidgets.QToolButton()
        self.browse.setObjectName("nxReplaceBrowse")
        self.browse.setText("Browse…")
        self.browse.setToolTip("Open a FreeCAD file and take a part of it")
        self.browse.clicked.connect(lambda: self._open_file())
        self.sections["Replacement Part"].add_widget(self.browse)
        self._fill()

    def _fill(self, choose=None):
        box = self.fields["Part"]
        box.clear()
        box.addItem("(choose)", None)
        self.parts = {}
        for label, obj in tools.replaceable_with(self.doc) if self.doc is not None else ():
            key = f"{obj.Document.Name}#{obj.Name}"
            self.parts[key] = obj
            box.addItem(label, key)
        if choose is not None:
            box.setCurrentIndex(max(0, box.findData(choose)))

    def _open_file(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(Gui.getMainWindow(), "Replacement Part",
                                                              os.path.dirname(self.doc.FileName or ""),
                                                              "FreeCAD (*.FCStd)")
        if path:
            self.add_file(path)

    def add_file(self, path):
        doc = next((d for d in App.listDocuments().values() if d.FileName and os.path.samefile(d.FileName, path)), None)
        if doc is None:
            doc = App.openDocument(path, True)
            App.setActiveDocument(self.doc.Name)
        mine = [o for _label, o in tools.replaceable_with(self.doc) if o.Document is doc]
        self._fill(f"{doc.Name}#{mine[0].Name}" if mine else None)
        self._chosen()

    def load(self, params):
        super().load(params)
        for flag in ("Joints", "All"):
            self.fields[flag].setChecked(bool(params[flag]))

    def extra_problems(self, params, picks):
        problems = super().extra_problems(params, picks)
        return problems + ([] if params["Part"] else ["choose the replacement part"])

    def perform(self, params):
        comps = [p.leaf for p in self.picks["components"]]
        if params["All"]:
            comps = list(dict.fromkeys(c for one in comps for c in tools.occurrences(self.asm, one)))
        return tools.replace(self.doc, self.asm, comps, self.parts[params["Part"]], params["Joints"])


class ReferenceSetPanel(OperationPanel):
    """Replace Reference Set, and the sets a part defines itself."""
    NAME = "Reference Sets"
    TYPES = (("Replace Reference Set", "show"), ("New Reference Set", "define"), ("Delete Reference Set", "drop"))
    STEPS = (_component_step(cue="Select component"),
             Step("objects", "objects", "Select Object", ("body", "feature", "sketch", "datum", "face", "edge"),
                  "Members of the Set", 1, cue="Select the objects of the set, in the part or in the tree"))
    FIELDS = (Field("Set", "Reference Set", "choice", "Model", "Reference Set"),
              Field("Name", "Name", "text", "", "Reference Set"))
    ONLY = {"objects": ("New Reference Set",), "Name": ("New Reference Set",),
            "Set": ("Replace Reference Set", "Delete Reference Set")}

    def _refill(self):
        box, first = self.fields["Set"], self.picks["components"][:1]
        names = tools.set_names(first[0].leaf) if first else list(tools.config.REFERENCE_SETS)
        if self.kind == "Delete Reference Set":
            names = [n for n in names if n not in tools.config.REFERENCE_SETS]
        if [box.itemData(i) for i in range(box.count())] == names:
            return
        now = box.currentData() or (tools.shown_set(first[0].leaf) if first else None)
        box.clear()
        for n in names:
            box.addItem(n, n)
        box.setCurrentIndex(max(0, box.findData(now)))

    def load(self, params):
        self._refill()
        super().load(params)

    def _chosen(self):
        self._refill()
        super()._chosen()

    def perform(self, params):
        comps, notes = [p.leaf for p in self.picks["components"]], []
        if self.kind == "New Reference Set":
            part = tools.part_of(comps[0])
            tools.define_set(part, params["Name"], list(dict.fromkeys(p.leaf for p in self.picks["objects"])))
            return [], [f"{params['Name']} belongs to {part.Label}; Replace Reference Set shows it"]
        if not params["Set"]:
            raise ValueError("this part has no reference set of its own")
        for comp in comps:
            if self.kind == "Delete Reference Set":
                tools.define_set(tools.part_of(comp), params["Set"], None)
                if tools.shown_set(comp) == params["Set"]:
                    tools.show_set(self.asm, comp, "Entire Part")
                continue
            also = [c.Label for c in tools.show_set(self.asm, comp, params["Set"]) if c not in comps]
            if also:
                notes.append(f"{', '.join(also)} shows the same part and changes with it")
        return [], notes


# ------------------------------------------------------------------ Show Degrees of Freedom
RED = (0.90, 0.10, 0.10)


class FreedomDisplay:
    """Arrows along the directions components can still move, and rings about the axes they can still turn about,
    kept up to date while they are shown."""

    def __init__(self, doc, asm):
        self.doc, self.asm = doc, asm
        self.key = None
        self.result = None
        from pivy import coin
        self.node = coin.SoAnnotation()                    # in front of the parts
        self.graph = Gui.getDocument(doc.Name).ActiveView.getSceneGraph()
        self.graph.addChild(self.node)
        self.timer = QtCore.QTimer()
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.update)
        self.timer.start()
        self.update()

    def update(self):
        try:
            if self.doc.Name not in App.listDocuments() or self.asm not in self.doc.Objects:
                raise ReferenceError
            key = repr([(c.Name, c.Placement.toMatrix().A, getattr(c, "Suppressed", False), c.Visibility)
                        for c in host.components(self.asm)]) + repr(
                [(j.Name, getattr(j, "Suppressed", False), str(getattr(j, "JointType", "")))
                 for j in host.joints(self.asm)])
        except (ReferenceError, RuntimeError):
            self.close()
            return
        if key != self.key:
            self.key = key
            self.draw()

    def draw(self):
        from pivy import coin
        self.result = tools.motion(self.doc, self.asm)
        self.node.removeAllChildren()
        if self.result is None:
            return
        place = coin.SoTransform()
        q = self.asm.getGlobalPlacement()
        place.translation.setValue(*q.Base)
        place.rotation.setValue(*q.Rotation.Q)
        self.node.addChild(place)
        look = coin.SoMaterial()
        look.diffuseColor.setValue(*RED)
        look.emissiveColor.setValue(*RED)
        self.node.addChild(look)
        style = coin.SoDrawStyle()
        style.lineWidth = 3
        self.node.addChild(style)
        for comp in host.components(self.asm):
            free = self.result["parts"].get(comp.Name)
            shape = getattr(comp, "Shape", None)
            if not free or not free["dof"] or shape is None or shape.isNull() or not comp.Visibility:
                continue
            box = shape.BoundBox
            size = max(box.DiagonalLength * 0.45, 1.0)
            for way in free["slides"]:
                self._arrow(coin, box.Center, App.Vector(*way), size)
            for point, way in free["turns"]:
                axis, at = App.Vector(*way), App.Vector(*point)
                at += axis * (box.Center - at).dot(axis)   # on the axis, beside the part
                self._ring(coin, at, axis, size * 0.5)

    def _line(self, coin, points):
        sep = coin.SoSeparator()
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(points), [tuple(p) for p in points])
        line = coin.SoLineSet()
        line.numVertices.setValue(len(points))
        sep.addChild(c)
        sep.addChild(line)
        self.node.addChild(sep)

    def _head(self, coin, at, way, size):
        sep = coin.SoSeparator()
        t = coin.SoTransform()
        t.translation.setValue(*at)
        t.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 1, 0), coin.SbVec3f(*way)))
        cone = coin.SoCone()
        cone.bottomRadius, cone.height = size * 0.06, size * 0.2
        sep.addChild(t)
        sep.addChild(cone)
        self.node.addChild(sep)

    def _arrow(self, coin, at, way, size):
        self._line(coin, [at - way * size, at + way * size])
        for s in (1, -1):
            self._head(coin, at + way * (s * size), way * s, size)

    def _ring(self, coin, at, axis, r):
        u = axis.cross(App.Vector(1, 0, 0) if abs(axis.x) < 0.9 else App.Vector(0, 1, 0)).normalize()
        v = axis.cross(u)
        points = [at + u * (r * math.cos(a)) + v * (r * math.sin(a)) for a in (k * math.radians(10) for k in range(31))]
        self._line(coin, points)
        self._head(coin, points[-1], (points[-1] - points[-2]).normalize(), r * 2)
        self._line(coin, [at - axis * (r * 1.3), at + axis * (r * 1.3)])

    def text(self):
        if self.result is None:
            return "Degrees of freedom need numpy, which this FreeCAD lacks"
        free = [f"{c.Label}: {self.result['parts'][c.Name]['dof']}" for c in host.components(self.asm)
                if self.result["parts"].get(c.Name, {}).get("dof")]
        unknown = [self.doc.getObject(n).Label for n in self.result["unknown"]]
        return (f"Degrees of freedom of the assembly: {self.result['total']}"
                + (" (" + ", ".join(free[:6]) + (", …" if len(free) > 6 else "") + ")" if free else
                   ": fully constrained")
                + (f"; not counted: {', '.join(unknown)}" if unknown else ""))

    def close(self):
        self.timer.stop()
        try:
            self.graph.removeChild(self.node)
        except Exception:
            pass                                           # the view is gone, and the arrows with it
        for name, shown in list(_shown.items()):
            if shown is self:
                del _shown[name]


_shown = {}


def toggle_freedom(doc=None):
    """Show or hide the free motions of the document's assembly; the display, or None when hidden."""
    doc = doc or App.ActiveDocument
    if doc.Name in _shown:
        _shown[doc.Name].close()
        return None
    asm = host.active_assembly(doc)
    if asm is None:
        raise ValueError("open or create an assembly first")
    _shown[doc.Name] = FreedomDisplay(doc, asm)
    return _shown[doc.Name]


class PanelCommand(FeatureCommand):
    def GetResources(self):
        path = icon_theme.asset_path(self.pixmap_from)
        return {"MenuText": self.name, "ToolTip": self.tip, "Pixmap": str(path) if path else ""}


class ShowAssemblyDOFCommand:
    def GetResources(self):
        path = icon_theme.asset_path("NXStyle_ShowAssemblyDOF")
        return {"MenuText": "Show Degrees of Freedom",
                "ToolTip": "Arrows and rings for every way the components can still move; again to hide them",
                "Pixmap": str(path) if path else ""}

    def IsActive(self):
        return App.ActiveDocument is not None and host.active_assembly(App.ActiveDocument) is not None

    def Activated(self):
        display = toggle_freedom()
        Gui.getMainWindow().statusBar().showMessage(display.text() if display is not None
                                                    else "Degrees of freedom hidden", 10000)


def replace_component(component):
    """Replace Component on one component (the Assembly Navigator's menu)."""
    return _start(ReplaceComponentPanel, component)


def reference_set(component):
    return _start(ReferenceSetPanel, component)


def _start(panel, component):
    if Gui.Control.activeDialog():
        return None
    return start_panel(panel(initial=[resolve_pick(component.Document.Name, component.Name, "")]))


COMMANDS = {
    "NXStyle_MirrorAssembly": PanelCommand(
        "Mirror Assembly", "Mirror components across a face or datum plane: the same part placed as its image, or a part "
        "of the opposite hand that follows the original", "NXStyle_MirrorAssembly", MirrorAssemblyPanel),
    "NXStyle_ReplaceComponent": PanelCommand(
        "Replace Component", "Show another part in a component's place; it keeps its position and constraints",
        "NXStyle_ReplaceComponent", ReplaceComponentPanel),
    "NXStyle_ReferenceSets": PanelCommand(
        "Reference Sets", "What a component shows of its part: Model, Entire Part, Empty, or a set of your own",
        "NXStyle_ReferenceSets", ReferenceSetPanel),
    "NXStyle_ShowAssemblyDOF": ShowAssemblyDOFCommand(),
}
