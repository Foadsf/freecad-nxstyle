# SPDX-License-Identifier: LGPL-2.1-or-later
"""The dialogs of Assembly Constraints, Pattern Component, WAVE Geometry Linker and Exploded View: command first, then
picks in the view, a preview of the parts where they will go, and one undo step (assembly_ops_ui.OperationPanel)."""

import FreeCAD as App

from . import assembly_core as core
from . import assembly_host as host
from . import assembly_tools as tools
from . import config
from .assembly_ops_ui import OperationPanel, PanelCommand, _component_step
from .direct_ui import Field, Step
from .feature_ui import start_panel

GEOMETRY = ("face", "edge")
WANTS = {"plane": "a flat face", "cylinder": "a cylindrical face", "circle": "a circular edge"}


class OnComponents(OperationPanel):
    """Picks are places on components: comp_sub() gives the component and the element on it."""

    TAKES = {}                  # step key -> {type: what it must be}

    def comp_sub(self, pick):
        return tools.component_of(self.asm, self.doc.getObject(pick.top), pick.sub)

    def _verdict_for(self, key, pick):
        ok, why = super()._verdict_for(key, pick)
        if not ok or self.component_step(key) or pick.kind not in GEOMETRY:
            return ok, why
        comp, sub = self.comp_sub(pick)
        if comp is None or not sub:
            return False, f"{pick.label} is not on a component of {self.asm.Label if self.asm else 'an assembly'}"
        want = self.TAKES.get(key, {}).get(self.kind)
        if want is not None and self.shape_kind(comp, sub) not in want:
            return False, f"{self.kind} takes {' or '.join(WANTS[w] for w in want)}; {pick.label} is not one"
        return self.fits(key, comp, sub)

    def fits(self, key, comp, sub):
        return True, ""

    @staticmethod
    def shape_kind(comp, sub):
        element = host.element_of(comp, sub)
        curve = getattr(element, "Curve", None) if element is not None and not getattr(element, "Faces", None) else None
        if curve is not None:
            return "circle" if type(curve).__name__ == "Circle" else type(curve).__name__.lower()
        return host.face_descriptor(comp, sub)["kind"]

    def on(self, key):
        return [self.comp_sub(p) for p in self.picks[key]]


def _done(result):
    """(objects, remarks) of a host function that answers (object or list or None, problems)."""
    made, notes = result
    if not made:
        raise ValueError("; ".join(notes) or "nothing was made")
    return (list(made) if isinstance(made, (list, tuple)) else [made]), list(notes)


# ------------------------------------------------------------------ Assembly Constraints
class ConstraintPanel(OnComponents):
    NAME = "Assembly Constraints"
    TYPES = tuple((n, None) for n in ("Touch Align", "Fit", "Center", "Concentric", "Distance", "Angle", "Parallel",
                                      "Perpendicular", "Bond", "Fix"))
    PAIR = ("Touch Align", "Fit", "Concentric", "Distance", "Angle", "Parallel", "Perpendicular")
    STEPS = (Step("pair", "pair", "Select Two Objects", GEOMETRY, "Geometry to Constrain", 2, 2,
                  hint="One on each component", cue="Select an object on each component"),
             Step("face", "face", "Select Face to Center", ("face",), "Geometry to Constrain", 1, 1,
                  hint="A flat face of the component that moves", cue="Select face of the component to center"),
             Step("between", "between", "Select Two Boundary Faces", ("face",), "Geometry to Constrain", 2, 2,
                  hint="Two parallel flat faces", cue="Select the two faces to center between"),
             Step("seats", "seats", "Select Seat Faces", ("face",), "Seat", 0, 2,
                  hint="A flat face of each part, to seat the one on the other", cue="Select seat faces (optional)"),
             _component_step("two", "Select Two Components", "Geometry to Constrain", 2, "Select components to bond"),
             _component_step("fixed", "Select Component", "Geometry to Constrain", None, "Select components to fix"))
    FIELDS = (Field("Orientation", "Orientation", "choice", None, "Placement",
                    options=(("Prefer the nearest", None), ("Touch", "touch"), ("Align", "align")),
                    tip="Touch: the faces look at each other; Align: they look the same way"),
              Field("Distance", "Distance", "distance", 10.0, "Placement"),
              Field("Angle", "Angle", "angle", 30.0, "Placement", low=0.0, high=180.0,
                    tip="Between the faces. 180\u00b0 minus the angle is the other way to stand"))
    ONLY = {"pair": PAIR, "face": ("Center",), "between": ("Center",), "seats": ("Fit",), "two": ("Bond",), "fixed": ("Fix",),
            "Orientation": ("Touch Align", "Distance"), "Distance": ("Distance",), "Angle": ("Angle",)}
    TAKES = {"pair": {"Touch Align": ("plane",), "Distance": ("plane",), "Fit": ("cylinder",), "Concentric": ("circle",),
                      "Angle": ("plane", "cylinder"), "Parallel": ("plane", "cylinder"),
                      "Perpendicular": ("plane", "cylinder")},
             "face": {"Center": ("plane",)}, "between": {"Center": ("plane",)}, "seats": {"Fit": ("plane",)}}

    def component_step(self, key):
        return key in ("two", "fixed")

    def _type_chosen(self, label):
        self.kind = label
        for key, picks in self.picks.items():              # two flat faces are no use to Fit
            self.picks[key] = []
            for pick in picks:
                if self._verdict_for(key, pick)[0]:
                    self.picks[key].append(pick)
        super()._type_chosen(label)

    def fits(self, key, comp, sub):
        others = [c for c, _s in self.on(key)]
        if key in ("pair", "seats") and comp in others and (comp, sub) not in self.on(key):
            return False, f"both are on {comp.Label}; select one on another component"
        if key == "seats" and self.picks["pair"] and comp not in [c for c, _s in self.on("pair")]:
            return False, f"{comp.Label} is not one of the two parts of this Fit"
        return True, ""

    def load(self, params):
        super().load(params)
        # the command's own type, not the one used last
        first = self.context.get("type")
        if first and not self.edit:
            self.kind = first
            self.type_list.setCurrentIndex(self.type_list.findData(first))
            self._show_type()

    def perform(self, params):
        doc, asm = self.doc, self.asm
        with host.within():
            if self.kind == "Fix":
                made, notes = [], []
                for comp in [p.leaf for p in self.picks["fixed"]]:
                    if host.is_fixed(asm, comp):
                        notes.append(f"{comp.Label} is fixed already")
                        continue
                    made += _done(host.fix_component(doc, asm, comp))[0]
                if not made:
                    raise ValueError("; ".join(notes))
                return made, notes
            if self.kind == "Bond":
                a, b = [p.leaf for p in self.picks["two"]]
                return _done(host.bond(doc, asm, a, b))
            if self.kind == "Center":
                (comp, sub), ((b1, s1), (b2, s2)) = self.on("face")[0], self.on("between")
                if comp in (b1, b2):
                    raise ValueError(f"{comp.Label} cannot be centered between its own faces")
                return _done(host.apply_center(doc, asm, comp, sub, b1, s1, b2, s2))
            (c1, s1), (c2, s2) = self.on("pair")
            if self.kind == "Fit":
                seat1 = seat2 = None
                if self.picks["seats"]:
                    seat1, seat2, problem = host.seat_faces(c1, s1, c2, s2, self.on("seats"))
                    if problem:
                        raise ValueError("select one flat seat face on each part, across its axis")
                made, notes = _done(host.apply_fit(doc, asm, c1, s1, c2, s2, seat1, seat2))
                if seat1 and len(made) < 2:
                    raise ValueError("; ".join(notes))
                return made, notes
            if self.kind in ("Touch Align", "Distance"):
                return _done(host.apply_touch_align(doc, asm, c1, s1, c2, s2, params["Orientation"],
                                                    params["Distance"] if self.kind == "Distance" else 0.0))
            return _done(host.apply_relation(doc, asm, self.kind, c1, s1, c2, s2,
                                             params["Angle"] if self.kind == "Angle" else None))


# ------------------------------------------------------------------ Pattern Component
AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


class PatternPanel(OnComponents):
    NAME = "Pattern Component"
    TYPES = (("Linear", "linear"), ("Circular", "circular"))
    TYPE_SECTION = "Layout"
    STEPS = (_component_step("component", "Select Component", "Component to Pattern", 1, "Select component to pattern"),
             Step("along", "along", "Select Direction or Axis", GEOMETRY, "Direction or Axis", 1, 1,
                  hint="An edge, a flat face (its normal) or a cylindrical one (its axis)", cue="Select direction or axis"))
    FIELDS = (Field("Along", "Vector", "choice", "X", "Direction or Axis",
                    options=(("X of the assembly", "X"), ("Y of the assembly", "Y"), ("Z of the assembly", "Z"),
                             ("Selected edge or face", "picked"), ("As it is now", "kept"))),
              Field("Reverse", "Reverse Direction", "flag", False, "Direction or Axis"),
              Field("Count", "Count", "integer", 3, "Spacing", low=2, high=999, tip="The component itself included"),
              Field("Pitch", "Pitch Distance", "length", 25.0, "Spacing"),
              Field("Turn", "Pitch Angle", "angle", 90.0, "Spacing", low=-360.0, high=360.0))
    ONLY = {"Pitch": ("Linear",), "Turn": ("Circular",)}

    def __init__(self, feature=None, initial=None, context=None):
        self.had = None                                    # (component, its pattern) the fields were filled from
        super().__init__(feature=feature, initial=initial, context=context)
        self._recall()

    def component_step(self, key):
        return key == "component"

    def used(self, name):
        if name == "along" and "Along" in getattr(self, "fields", {}):
            return self.fields["Along"].currentData() == "picked"
        return super().used(name)

    def load(self, params):
        # "As it is now" was about the component changed last
        super().load(dict(params, Along="X") if params["Along"] == "kept" else params)

    def _recall(self):
        """A component that has a pattern brings it into the dialog, to be changed."""
        comp = self.picks["component"][0].leaf if self.picks["component"] else None
        if comp is None or (self.had and self.had[0] == comp.Name):
            return
        was = None if self.done else host.pattern_params(comp)
        self.had = comp.Name, was
        if was is None:
            return
        self.kind = dict((v, k) for k, v in self.TYPES)[was["layout"]]
        self.type_list.setCurrentIndex(self.type_list.findData(self.kind))
        for prop, value in (("Count", was["count"]), ("Turn", was["angle_pitch"])):
            self.fields[prop].setValue(value)
        self.fields["Pitch"].set_value_mm(abs(was["pitch"]))
        self.fields["Reverse"].setChecked(was["pitch"] < 0 and self.kind == "Linear")
        self.fields["Along"].setCurrentIndex(self.fields["Along"].findData("kept"))
        self._show_type()

    def _chosen(self):
        self._recall()
        self._show_type()
        if not self.used("along"):
            self.picks["along"] = []
        super()._chosen()

    def _along(self, params):
        """(point, direction) in the assembly."""
        how = params["Along"]
        if how == "kept":
            was = self.had and self.had[1]
            if was is None:
                raise ValueError("this component has no pattern yet: choose a direction")
            return App.Vector(*was["center"]), App.Vector(*(was["direction"] if self.kind == "Linear" else was["axis"]))
        if how in AXES:
            return App.Vector(), App.Vector(*AXES[how])
        comp, sub = self.on("along")[0]
        element = host.element_of(comp, sub)
        look = host.face_descriptor(comp, sub)
        if look.get("normal"):
            return App.Vector(*look["center"]), App.Vector(*look["normal"])
        of = getattr(element, "Surface", None) if element.Faces else getattr(element, "Curve", None)
        if hasattr(of, "Axis"):
            return App.Vector(getattr(of, "Center", None) or of.Location), App.Vector(of.Axis)
        if hasattr(of, "Direction"):
            return App.Vector(of.Location), App.Vector(of.Direction)
        raise ValueError("this edge or face has no direction: select a straight edge, a circle, or a flat or round face")

    def perform(self, params):
        comp = self.picks["component"][0].leaf
        at, way = self._along(params)
        if params["Reverse"] and params["Along"] != "kept":
            way = way * -1
        pitch = params["Pitch"] * (-1 if params["Reverse"] and params["Along"] == "kept" else 1)
        with host.within():
            ok, notes = host.apply_component_pattern(self.doc, self.asm, comp, {
                "layout": dict(self.TYPES)[self.kind], "count": params["Count"], "pitch": pitch,
                "direction": tuple(way), "angle_pitch": params["Turn"], "axis": tuple(way), "center": tuple(at)})
        if not ok:
            raise ValueError("; ".join(notes))
        return [], []


# ------------------------------------------------------------------ WAVE Geometry Linker
class WavePanel(OnComponents):
    NAME = "WAVE Geometry Linker"
    TYPES = (("Link Geometry", "link"), ("Update Links", "update"))
    STEPS = (Step("geometry", "geometry", "Select Geometry", ("face", "edge", "component", "body", "feature", "sketch", "datum"),
                  "Geometry", 1, None, hint="Faces, edges, sketches or whole parts of other components",
                  cue="Select geometry to link"),)
    FIELDS = (Field("Whole", "Link the Whole Part", "flag", False, "Geometry", tip="Also when a face of it is picked"),
              Field("Update", "Associative", "choice", "synchronized", "Update",
                    options=tuple((text, key) for key, text in core.WAVE_UPDATE)),
              Field("Link", "Links in This Part", "choice", None, "Links"))
    ONLY = {"geometry": ("Link Geometry",), "Whole": ("Link Geometry",), "Update": ("Link Geometry",),
            "Link": ("Update Links",)}

    def _fill(self):
        box = self.fields["Link"]
        now = box.currentData()
        box.clear()
        links = host.wave_links(self.doc) if self.doc is not None else []
        if not links:
            box.addItem("No links yet", None)
        for link in links:
            box.addItem(f"{link['label']} \u2014 " + (f"BROKEN: {link['broken']}" if link["broken"] else
                                                      f"{link['type']} of {link['source_label']}, {link['update']}"), link["name"])
        box.setCurrentIndex(max(0, box.findData(now)))

    def load(self, params):
        self._fill()
        super().load(params)

    def _type_chosen(self, label):
        self._rewind()                                     # what is only previewed is no link yet
        self._fill()
        super()._type_chosen(label)

    def _verdict_for(self, key, pick):
        if not self.used(key):
            return False, f"{self.kind} takes no picks"
        if pick.leaf is not None and pick.leaf.Name in self.created:
            return False, f"{pick.label} is made by this {self.NAME}"
        comp, _sub = self.comp_sub(pick)
        return (True, "") if comp is not None else (False, f"{pick.label} is not on a component")

    def _translate(self, key, pick):
        return pick

    def perform(self, params):
        with host.within():
            if self.kind == "Update Links":
                link = self.doc.getObject(params["Link"] or "")
                if link is None:
                    raise ValueError("there is no link to update")
                broken = host.wave_broken(link)
                if broken:
                    raise ValueError(f"{link.Label} is broken: {broken}")
                ok, notes = host.wave_update(self.doc, link)
                if not ok:
                    raise ValueError("; ".join(notes))
                return [], [f"{link.Label} is up to date"]
            made, seen = [], []
            for pick in self.picks["geometry"]:
                comp, sub = self.comp_sub(pick)
                sub = "" if params["Whole"] or pick.kind == "component" else sub
                if (comp, sub) in seen:
                    continue
                seen.append((comp, sub))
                element = sub if pick.element or not sub else ""
                made += _done(host.wave_create(self.doc, comp, element, core.wave_type(pick.leaf.TypeId, pick.element)
                                               if element else "body", params["Update"], container=self.asm))[0]
            return made, []


# ------------------------------------------------------------------ Exploded View
class ExplodePanel(OperationPanel):
    NAME = "Exploded View"
    TYPES = (("New Exploded View", "new"), ("Edit Exploded View", "edit"), ("Saved Exploded View", "saved"))
    STEPS = (_component_step(cue="Select components to explode"),)
    FIELDS = (Field("Way", "Direction", "choice", "", "Explosion",
                    options=(("Away from the assembly's middle", ""), ("Along X", "X"), ("Along Y", "Y"), ("Along Z", "Z"))),
              Field("Distance", "Distance", "distance", 30.0, "Explosion"),
              Field("Lines", "Tracelines", "flag", True, "Explosion"),
              Field("Name", "Name", "text", "", "Explosion", tip="Empty: Exploded View"),
              Field("View", "View", "choice", None, "Saved Views"),
              Field("Act", "Action", "choice", "explode", "Saved Views",
                    options=(("Explode", "explode"), ("Restore Assembly", "restore"), ("Place on Drawing", "drawing"),
                             ("Delete", "delete"))))
    MOVES = ("New Exploded View", "Edit Exploded View")
    ONLY = {"components": MOVES, "Way": MOVES, "Distance": MOVES, "Lines": MOVES, "Name": ("New Exploded View",),
            "View": ("Saved Exploded View",), "Act": ("Saved Exploded View",)}

    def __init__(self, feature=None, initial=None, context=None):
        # load() finds the type from the assembly and the parts picked. Until then it is one that takes parts: with the
        # type of the last use, Saved Exploded View after a restore, the picked parts would be refused
        super().__init__(feature, initial, {"type": "New Exploded View", **(context or {})})

    def load(self, params):
        box = self.fields["View"]
        box.clear()
        views = host.exploded_views(self.asm) if self.asm is not None else []
        for v in views:
            box.addItem(v.Label + (" (exploded)" if v.NXExplodedApplied else ""), v.Name)
        if not views:
            box.addItem("No exploded views yet", None)
        now = next((v for v in views if v.NXExplodedApplied), None)
        # while the assembly is exploded, picked parts move further in that view, and no parts means: put it back
        kind = "New Exploded View" if now is None else "Edit Exploded View" if any(self.picks.values()) else \
            "Saved Exploded View"
        super().load(dict(params, type=kind, View=now.Name if now else None, Name="", Act="restore" if now else "explode"))

    def perform(self, params):
        doc, asm = self.doc, self.asm
        with host.within():
            if self.kind == "Saved Exploded View":
                view = doc.getObject(params["View"] or "")
                if view is None:
                    raise ValueError("there is no exploded view yet: make one with New Exploded View")
                act = params["Act"]
                if act == "drawing":
                    if not self.finishing:
                        return [], [f"OK draws {view.Label} on a sheet of its own"]
                    return _done(host.exploded_to_drawing(doc, asm, view))[0][:0], []
                ok, notes = host.exploded_apply(doc, view, act == "explode")
                if not ok:
                    raise ValueError("; ".join(notes))
                if act == "delete":
                    lines = doc.getObject(view.Name + "Tracelines")
                    for o in (lines, view):
                        if o is not None:
                            doc.removeObject(o.Name)
                return [], notes
            comps = [p.leaf for p in self.picks["components"]]
            if not params["Distance"]:
                raise ValueError("Distance is zero: nothing would move")
            if self.kind == "Edit Exploded View":
                view = next((v for v in host.exploded_views(asm) if v.NXExplodedApplied), None)
                if view is None:
                    raise ValueError("the assembly is not exploded: make a New Exploded View, or explode a saved one")
                further = tools.explosion(asm, comps, params["Distance"], AXES.get(params["Way"]))
                for ok, notes in (host.exploded_apply(doc, view, False), host.exploded_extend(doc, view, further)):
                    if not ok:
                        raise ValueError("; ".join(notes))
                view.NXTracelines = params["Lines"]
                ok, notes = host.exploded_apply(doc, view, True)
                if not ok:
                    raise ValueError("; ".join(notes))
                return [view], [f"{len(comps)} component(s) move further in {view.Label}"]
            for other in host.exploded_views(asm):         # where the parts belong, not where another explosion put them
                if other.NXExplodedApplied:
                    host.exploded_apply(doc, other, False)
            steps = tools.explosion(asm, comps, params["Distance"], AXES.get(params["Way"]))
            view = _done(host.exploded_create(doc, asm, steps, abs(params["Distance"]), params["Name"] or "Exploded View"))[0][0]
            view.NXTracelines = params["Lines"]
            ok, notes = host.exploded_apply(doc, view, True)
            if not ok:
                raise ValueError("; ".join(notes))
            return [view], ["The constraints rest while the assembly is exploded; Restore Assembly brings them back"]


# ------------------------------------------------------------------ commands
class ConstraintCommand(PanelCommand):
    """Assembly Constraints, opened at one of its types."""

    def __init__(self, name, tip, icon, kind):
        super().__init__(name, tip, icon, ConstraintPanel)
        self.kind = kind

    def Activated(self):
        start_with(ConstraintPanel, context={"type": self.kind})


class WaveCommand(PanelCommand):
    def GetResources(self):
        return dict(super().GetResources(), Pixmap=config.resource("icons", "wave_linker.svg"))


def start_with(panel, component=None, context=None):
    import FreeCADGui as Gui
    from .feature_ui import resolve_pick, selection_picks
    if Gui.Control.activeDialog():
        return None
    picks = selection_picks() if component is None else [resolve_pick(component.Document.Name, component.Name, "")]
    return start_panel(panel(initial=picks, context=context))


def pattern_component(component):
    """Pattern Component on one component (the Assembly Navigator's menu)."""
    return start_with(PatternPanel, component)


COMMANDS = {
    "NXStyle_AssemblyConstraints": ConstraintCommand(
        "Assembly Constraints", "Touch, align, fit, center, space, turn, weld or fix components: pick the type, then the "
        "geometry", "NXStyle_AssemblyConstraints", None),
    "NXStyle_ConstraintDistance": ConstraintCommand(
        "Distance", "Keep flat faces of two components a distance apart", "NXStyle_ConstraintDistance", "Distance"),
    "NXStyle_Bond": ConstraintCommand(
        "Bond", "Weld two components together where they stand", "NXStyle_Bond", "Bond"),
    "NXStyle_TouchAlign": ConstraintCommand(
        "Touch/Align", "Bring flat faces of two components into one plane, facing each other or the same way",
        "NXStyle_TouchAlign", "Touch Align"),
    "NXStyle_Fit": ConstraintCommand(
        "Fit", "Put a pin on the axis of its hole, and seat it when seat faces are selected", "NXStyle_Fit", "Fit"),
    "NXStyle_Center": ConstraintCommand(
        "Center", "Center a component between two parallel faces", "NXStyle_Center", "Center"),
    "NXStyle_PatternComponent": PanelCommand(
        "Pattern Component", "Repeat a component in a line or a circle; again on a patterned one changes its pattern",
        "NXStyle_PatternComponent", PatternPanel),
    "NXStyle_WaveLinker": WaveCommand(
        "WAVE Geometry Linker", "Link faces, edges, sketches or whole parts of other components into this assembly",
        "NXStyle_WaveLinker", WavePanel),
    "NXStyle_ExplodedView": PanelCommand(
        "Exploded View", "Move components apart along tracelines, saved in the assembly; bring them back, or draw them",
        "NXStyle_ExplodedView", ExplodePanel),
}
