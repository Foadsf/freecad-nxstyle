# SPDX-License-Identifier: LGPL-2.1-or-later
"""The NX dialogs of the synchronous and design features (direct_feature), on the shared session of feature_ui:
command, then select; a live preview; OK, Apply and Cancel; Edit Parameters and a double click reopen them.

A dialog is data: the steps that collect picks, the fields that take values, and the feature class that does the work.
One with a Type list has a class per type, and shows the steps and fields that type uses.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import direct_feature as df
from . import icon_theme, selection_core
from .block_ui import AngleField, LengthField
from .feature_core import merged
from .feature_ui import CollectorSpec, FeatureCommand, FeaturePanel, _remembered, make_pick, resolve_pick, start_panel
from .qt import QtWidgets

CURVES = ("sketch", "edge", "feature")
VECTOR = ("edge", "face", "datum")
PLANE = ("face", "datum")


class Step:
    """One collector. prop: the reference property its picks go to; None: the faces or edges that are changed."""

    def __init__(self, key, prop, label, kinds, section, minimum=1, maximum=None, rule=False, default_rule="single",
                 hint="", cue=""):
        self.key, self.prop, self.label, self.kinds, self.section = key, prop, label, tuple(kinds), section
        self.minimum, self.maximum, self.rule, self.default_rule = minimum, maximum, rule, default_rule
        self.hint, self.cue = hint, cue or label


class Field:
    """One value. kind: length, distance (signed, with Reverse Direction), angle, integer, flag, choice or text."""

    def __init__(self, prop, label, kind, default, section, options=(), low=None, high=None, tip=""):
        self.prop, self.label, self.kind, self.default, self.section = prop, label, kind, default, section
        self.options, self.low, self.high, self.tip = options, low, high, tip


class _Core:
    """What FeaturePanel asks of a command's core module, from the dialog's own data."""

    def __init__(self, defaults, not_offered):
        self.DEFAULTS, self.NOT_OFFERED = defaults, list(not_offered)

    def merged(self, params=None, remembered=None):
        return merged(self.DEFAULTS, params, remembered)

    @staticmethod
    def validate(_params):
        return []


class DirectPanel(FeaturePanel):
    TYPES = ()                 # (label, feature class): more than one gives the Type list
    STEPS = ()
    FIELDS = ()
    ONLY = {}                  # step key or field property -> the type labels it is for (default: all)
    NOT_OFFERED = ()
    TYPE_SECTION = "Type"
    SEED = None                # (property, function of the first picked element): the value it has now
    APPLY_CLEARS = None

    def __init__(self, feature=None, initial=None, context=None):
        self.kind = self.TYPES[0][0]
        if feature is not None:
            self.kind = next(label for label, cls in self.TYPES if type(feature.Proxy) is cls)
        else:                      # before the selection is taken: what fits depends on the type
            wanted = (context or {}).get("type") or _remembered.get(self.NAME, {}).get("type")
            self.kind = wanted if wanted in dict(self.TYPES) else self.kind
        defaults = {f.prop: f.default for f in self.FIELDS}
        defaults.update(type=self.kind, preview=True)
        self.CORE = _Core(defaults, self.NOT_OFFERED)
        self.seeded = None
        self.steps = {s.key: s for s in self.STEPS}
        for s in self.STEPS:
            selection_core.CUE_TEXT.setdefault(self.NAME, {})[s.key] = s.cue
        super().__init__(feature=feature, initial=initial, context=context)
        self._seed()

    # ------------------------------------------------------------ the dialog
    def cls(self):
        return dict(self.TYPES)[self.kind]

    def used(self, name):
        return self.kind in self.ONLY.get(name, (self.kind,))

    def main(self):
        return next((s.key for s in self.STEPS if s.prop is None), None)

    def collectors(self):
        return [CollectorSpec(s.key, s.label, s.kinds, minimum=s.minimum if self.used(s.key) else 0,
                              maximum=s.maximum, rule=s.rule, default_rule=s.default_rule,
                              one_owner=False, hint=s.hint) for s in self.STEPS]

    def build_form(self, dlg):
        self.fields, self.sections, self.rows = {}, {}, {}

        def section(title):
            if title not in self.sections:
                self.sections[title] = dlg.add_section(title)
            return self.sections[title]
        if len(self.TYPES) > 1:
            self.type_list = QtWidgets.QComboBox()
            self.type_list.setObjectName("nxType")
            self.type_list.setAccessibleName(self.TYPE_SECTION)
            for label, _cls in self.TYPES:
                self.type_list.addItem(label, label)
            self.type_list.setEnabled(not self.edit)
            section(self.TYPE_SECTION).add_widget(self.type_list)
            self.type_list.activated.connect(lambda _i: self._type_chosen(self.type_list.currentData()))
        order = []
        for item in (*self.STEPS, *self.FIELDS):
            if item.section not in order:
                order.append(item.section)
        for title in order:
            for s in self.STEPS:
                if s.section == title:
                    self.rows[s.key] = section(title), self.collector_block(section(title), s.key)
            for f in self.FIELDS:
                if f.section == title:
                    self._add_field(section(title), f)
        self._show_type()

    def _add_field(self, section, f):
        name = f"nx{self.NAME.replace(' ', '')}{f.prop}"
        if f.kind in ("length", "distance"):
            w = LengthField(name, minimum=0.0 if f.kind == "length" else -1e7)
            w.changed.connect(self._changed)
        elif f.kind == "angle":
            w = AngleField(name, minimum=-360.0 if f.low is None else f.low, maximum=360.0 if f.high is None else f.high)
            w.valueChanged.connect(lambda _v: self._changed())
        elif f.kind == "integer":
            w = QtWidgets.QSpinBox()
            w.setRange(f.low or 1, f.high or 1000)
            w.valueChanged.connect(lambda _v: self._changed())
        elif f.kind == "text":
            w = QtWidgets.QLineEdit()
            w.textChanged.connect(lambda _t: self._changed())
        elif f.kind == "flag":
            w = QtWidgets.QCheckBox(f.label)
            w.toggled.connect(lambda _on: self._chosen())
        else:
            w = QtWidgets.QComboBox()
            for text, value in f.options:
                w.addItem(text, value)
            w.activated.connect(lambda _i: self._chosen())
        w.setObjectName(name)
        w.setAccessibleName(f.label)
        if f.tip:
            w.setToolTip(f.tip)
        self.fields[f.prop] = w
        self.rows[f.prop] = section, w
        if f.kind == "flag":
            section.add_widget(w)
        else:
            section.add_row(f.label, w)
        if f.kind == "distance":
            flip = QtWidgets.QToolButton()
            flip.setObjectName(name + "Reverse")
            flip.setText("Reverse Direction")
            flip.clicked.connect(lambda _on=False, prop=f.prop: self._reverse(prop))
            section.add_widget(flip)
            self.rows[f.prop + " reverse"] = section, flip

    def _reverse(self, prop):
        self.fields[prop].set_value_mm(-(self.fields[prop].value_mm() or 0.0))
        self._chosen()

    def _show_type(self):
        """Only the steps and fields the chosen type uses."""
        for name, (section, widget) in self.rows.items():
            section.set_row_visible(widget, self.used(name.replace(" reverse", "")))
        for title, section in self.sections.items():
            if title != self.TYPE_SECTION:
                names = [n for n, (s, _w) in self.rows.items() if s is section]
                section.setVisible(any(self.used(n.replace(" reverse", "")) for n in names))
        for key, step in self.steps.items():
            self.specs[key].minimum = step.minimum if self.used(key) else 0
            if key in self.blocks:
                self.blocks[key].minimum = self.specs[key].minimum
        if self.active is not None and not self.used(self.active):
            self.active = next((k for k in self.specs if self.used(k)), None)

    def _type_chosen(self, label):
        self.kind = label
        for key in self.picks:
            if not self.used(key):
                self.picks[key] = []
        self._show_type()
        self._advance()
        self._chosen()

    def load(self, params):
        if not self.edit and params["type"] in dict(self.TYPES) and len(self.TYPES) > 1:
            self.kind = params["type"]
            self.type_list.setCurrentIndex(self.type_list.findData(self.kind))
            self._show_type()
        elif len(self.TYPES) > 1:
            self.type_list.setCurrentIndex(self.type_list.findData(self.kind))
        for f in self.FIELDS:
            w, v = self.fields[f.prop], params[f.prop]
            if f.kind in ("length", "distance"):
                w.set_value_mm(v)
            elif f.kind == "flag":
                w.setChecked(bool(v))
            elif f.kind == "choice":
                w.setCurrentIndex(max(0, w.findData(v)))
            elif f.kind == "text":
                w.setText(v or "")
            else:
                w.setValue(v)

    def values(self):
        out = {"type": self.kind}
        for f in self.FIELDS:
            w = self.fields[f.prop]
            if f.kind in ("length", "distance"):
                out[f.prop] = w.value_mm()
            elif f.kind == "flag":
                out[f.prop] = w.isChecked()
            elif f.kind == "choice":
                out[f.prop] = w.currentData()
            elif f.kind == "text":
                out[f.prop] = w.text().strip()
            else:
                out[f.prop] = w.value()
        return out

    def _seed(self):
        """Show the size the first picked face has now, as the value to change."""
        main = self.main()
        if self.SEED is None or self.edit or main is None:
            return
        first = self.picks[main][0] if self.picks[main] else None
        if first is None:
            self.seeded = None
        elif self.seeded != first.key:
            self.seeded = first.key
            prop, measure = self.SEED
            try:
                self.fields[prop].set_value_mm(measure(first.leaf.Shape.getElement(first.element)))
            except Exception:
                pass

    def _chosen(self):
        self._seed()
        super()._chosen()

    # ------------------------------------------------------------ picks
    def _verdict_for(self, key, pick):
        if not self.used(key):
            return False, f"{self.NAME} with type {self.kind} takes no {self.steps[key].label}"
        ok, why = super()._verdict_for(key, pick)
        if not ok:
            return ok, why
        step, leaf = self.steps[key], pick.leaf
        if step.prop is None:
            base = leaf.Tip if leaf.isDerivedFrom("PartDesign::Body") else leaf
            shape = getattr(base, "Shape", None)
            if shape is None or shape.isNull() or not shape.Solids:
                return False, f"{self.NAME} changes a solid; {pick.label} is not on one"
            others = [p for p in self.picks[key] if p.leaf is not None]
            if others and self._base_of(others[0]) is not base:
                return False, f"{self.NAME} works on one body at a time; {pick.label} is on another"
            mine = self.feature()
            now = mine.Proxy.base(mine) if mine is not None and self.edit else None
            if pick.body is not None and base is not (now or self._tip(pick.body)):
                return False, f"{pick.label} is not on the part as it is now; select on the last feature"
            if now is not None and base is not now:
                return False, f"this feature changes {now.Label}; {pick.label} is not on it"
        else:
            if pick.kind == "feature" and tuple(step.kinds) == CURVES and getattr(leaf.Shape, "Faces", None):
                return False, f"{pick.label} is a solid or a sheet; select its edges"
            mine = self.feature()
            if mine is not None and (leaf is mine or leaf in mine.InListRecursive) and not leaf.isDerivedFrom(
                    "PartDesign::Body"):
                return False, f"{pick.label} comes after this feature"
        return True, ""

    def _route(self, pick):
        """The collector a pick goes to: the active one, or the next that still needs one when only that can take it."""
        if self.active is None or pick is None:
            return self.active
        try:
            mine = self._on_base(pick)
            if self._verdict_for(self.active, mine)[0]:
                return self.active
            return next((k for k, spec in self.specs.items() if k != self.active and self.used(k)
                         and len(self.picks[k]) < spec.minimum and self._verdict_for(k, mine)[0]), self.active)
        except ValueError:
            return self.active

    def verdict(self, pick):
        was = self.active
        self.active = self._route(pick)
        try:
            return super().verdict(pick)
        finally:
            self.active = was

    def addSelection(self, doc, obj, sub, _pnt=None):
        if self.busy or not self.open:
            return
        self.active = self._route(resolve_pick(doc, obj, sub))
        super().addSelection(doc, obj, sub, _pnt)

    def _tip(self, body):
        """The Body's last feature, not counting the preview."""
        mine = self.feature()
        return mine.BaseFeature if mine is not None and body.Tip is mine else body.Tip

    @staticmethod
    def _base_of(pick):
        return pick.leaf.Tip if pick.leaf.isDerivedFrom("PartDesign::Body") else pick.leaf

    def base(self):
        main = self.main()
        picks = self.picks.get(main) or [] if self.used(main) else []
        if not picks:
            return None
        leaf = picks[0].leaf
        return self._tip(leaf) if leaf.isDerivedFrom("PartDesign::Body") else leaf

    def preview_base(self):
        f = self.feature()
        return f.Proxy.base(f) if f is not None and df.is_direct(f) and f.Proxy.ELEMENTS else None

    def picks_from_feature(self, feature):
        doc, out = feature.Document.Name, {}
        for s in self.STEPS:
            prop = s.prop or type(feature.Proxy).ELEMENTS
            if prop is None or prop not in feature.PropertiesList:
                continue
            picks = [make_pick(doc, obj, sub) for obj, sub in df.links(getattr(feature, prop))]
            out[s.key] = [p for p in picks if p is not None]
        return out

    def params_from_feature(self, feature):
        out = {"type": self.kind}
        for f in self.FIELDS:
            if f.prop in feature.PropertiesList:
                v = df.Feature.value(feature, f.prop)
                out[f.prop] = v if f.kind not in ("integer",) else int(v)
        return out

    # ------------------------------------------------------------ the feature
    def body(self):
        return df.body_of(self.base())

    def _ensure_feature(self, params):
        f, base, cls = self.feature(), self.base(), self.cls()
        if f is not None and not self.edit and (type(f.Proxy) is not cls or (cls.ELEMENTS and self.preview_base()
                                                                             not in (None, base))):
            self._drop(f)
            f = None
        if f is not None:
            return f
        if base is not None and getattr(base, "ViewObject", None) is not None:
            self.visibility.setdefault(base.Name, base.ViewObject.Visibility)
        f = df.new(cls, self.doc, base)
        self.feature_name = f.Name
        return f

    def _drop(self, f):
        """Take the preview away again (another type, or another solid picked)."""
        body, base = df.body_of(f), self.preview_base()
        if body is not None:
            body.removeObject(f)
        self.doc.removeObject(f.Name)
        if body is not None and base is not None:
            body.Tip = base
        for name, shown in self.visibility.items():
            o = self.doc.getObject(name)
            if o is not None:
                o.ViewObject.Visibility = shown
        self.visibility = {}
        self.feature_name = None

    def setup_feature(self, feature, picks, params):
        cls = type(feature.Proxy)
        for s in self.STEPS:
            if not self.used(s.key):
                continue
            if s.prop is None:
                value = (self.base(), [p.element for p in self.elements(picks[s.key]) if p.element])
                have = getattr(feature, cls.ELEMENTS) or (None, [])
                if have[0] is not value[0] or list(have[1]) != value[1]:
                    setattr(feature, cls.ELEMENTS, value)
            else:
                value = [(p.leaf, p.element) for p in picks[s.key]]
                if df.links(getattr(feature, s.prop)) != value:
                    setattr(feature, s.prop, value)

    def elements(self, picks):
        """The picks the feature gets (Resize Face adds the holes of equal radius here)."""
        return picks

    def apply_params(self, feature, params, picks):
        skipped = []
        for f in self.FIELDS:
            if self.used(f.prop) and f.prop in feature.PropertiesList:
                try:
                    if df.Feature.value(feature, f.prop) != params[f.prop]:
                        setattr(feature, f.prop, params[f.prop])
                except Exception as e:
                    skipped.append((f.label, str(e)))
        feature.touch()
        return skipped

    def build_error(self, result):
        """The feature's own sentence, without its name in front (the dialog's title says it)."""
        text = result.getStatusString() or "it cannot be built with these values"
        return text.split(f"{type(result.Proxy).TITLE}: ", 1)[-1]


# ------------------------------------------------------------------ the dialogs
def _faces(label="Select Face", section="Face", rule="face", maximum=None, hint="", cue=""):
    return Step("faces", None, label, ("face",), section, maximum=maximum, rule=rule, hint=hint, cue=cue)


class PullFacePanel(DirectPanel):
    NAME = "Pull Face"
    TYPES = (("Pull Face", df.PullFace),)
    STEPS = (_faces(section="Face to Pull", cue="Select planar face to pull"),
             Step("vector", "Vector", "Specify Vector", VECTOR, "Distance", 0, 1,
                  hint="An edge, axis or face normal to pull along; empty: along each face's own normal",
                  cue="Specify the direction (optional; empty pulls along the normal)"))
    FIELDS = (Field("Distance", "Distance", "distance", 5.0, "Distance"),)


class OffsetRegionPanel(DirectPanel):
    NAME = "Offset Region"
    TYPES = (("Offset Region", df.OffsetRegion),)
    STEPS = (_faces(section="Face to Offset", cue="Select face to offset (planar or curved)"),)
    FIELDS = (Field("Distance", "Distance", "distance", 5.0, "Offset"),)


class MoveFacePanel(DirectPanel):
    NAME = "Move Face"
    TYPES = (("Move Face", df.MoveFace),)
    STEPS = (_faces(section="Face", cue="Select face to move (all faces of a pocket or boss move it whole)"),
             Step("vector", "Vector", "Specify Vector", VECTOR, "Transform", 0, 1,
                  hint="An edge, axis or face normal to move along; empty: the first face's normal",
                  cue="Specify the direction (optional for a planar face)"),
             Step("axis", "Axis", "Specify Axis", VECTOR, "Rotation", 0, 1,
                  hint="An edge, a cylinder or a datum axis to turn about", cue="Specify the axis to turn about"))
    FIELDS = (Field("Distance", "Distance", "distance", 5.0, "Transform"),
              Field("Angle", "Angle", "angle", 0.0, "Rotation"))

    def load(self, params):
        super().load(params)
        if not self.edit:                          # a remembered turn without its axis would only raise an error
            self.fields["Angle"].setValue(0.0)


class ReplaceFacePanel(DirectPanel):
    NAME = "Replace Face"
    TYPES = (("Replace Face", df.ReplaceFace),)
    STEPS = (_faces(section="Original Face", cue="Select face to replace"),
             Step("replacement", "Replacement", "Select Face", PLANE, "Replacement Face", 1, 1,
                  hint="A planar face of any part, or a datum plane", cue="Select replacement face or datum plane"))
    FIELDS = (Field("Offset", "Distance", "distance", 0.0, "Offset"),)
    NOT_OFFERED = (("curved replacement faces", "the kernel extends planar faces only"),)

    def load(self, params):
        super().load(params)
        if not self.edit:
            self.fields["Offset"].set_value_mm(0.0)


class MakeCoplanarPanel(ReplaceFacePanel):
    NAME = "Make Coplanar"
    TYPES = (("Make Coplanar", df.MakeCoplanar),)
    STEPS = (_faces(section="Motion Face", rule=False, maximum=1, cue="Select face to move"),
             Step("stationary", "Replacement", "Select Face", PLANE, "Stationary Face", 1, 1,
                  hint="The face it becomes coplanar with, on any part, or a datum plane",
                  cue="Select stationary face or datum plane"))
    NOT_OFFERED = ()


class MakeCoaxialPanel(DirectPanel):
    NAME = "Make Coaxial"
    TYPES = (("Make Coaxial", df.MakeCoaxial),)
    STEPS = (_faces(section="Motion Face", rule=False, maximum=1, cue="Select cylindrical face to move"),
             Step("stationary", "Stationary", "Select Face", ("face",), "Stationary Face", 1, 1,
                  hint="The cylinder whose axis it takes, on any part", cue="Select stationary cylindrical face"))


def _radius(face):
    r = getattr(face.Surface, "Radius", None)
    return r if r is not None else face.Surface.MinorRadius


class ResizeFacePanel(DirectPanel):
    NAME = "Resize Face"
    TYPES = (("Resize Face", df.ResizeFace),)
    STEPS = (_faces(section="Face to Resize", rule=False, cue="Select cylindrical face of a hole or boss"),)
    FIELDS = (Field("Equal", "Equal Radius", "flag", False, "Face to Resize",
                    tip="Face Finder: resize every hole (or boss) with the radius of the selected ones"),
              Field("Diameter", "Diameter", "length", 10.0, "Size"))
    SEED = "Diameter", lambda face: 2 * face.Surface.Radius

    def elements(self, picks):
        if not self.fields["Equal"].isChecked() or not picks:
            return picks
        from . import face_finder_core as finder
        faces = finder.extract_face_descriptors_occt(picks[0].leaf.Shape)
        by_name, out = {d.name: d for d in faces}, list(picks)
        have = {p.element for p in out}
        for p in picks:
            for name in finder.find_equal_radius_faces(by_name[p.element], faces, match_concavity=True, holes_only=False):
                if name not in have:
                    have.add(name)
                    out.append(make_pick(p.doc, p.leaf, name))
        return out

    def extra_problems(self, params, picks):
        return _unchanged(self, picks, params["Diameter"], "Diameter", lambda f: 2 * _radius(f), "diameter")


def _unchanged(panel, picks, value, _prop, measure, noun):
    if panel.edit or value is None:
        return []
    for p in picks["faces"]:
        try:
            if abs(measure(p.leaf.Shape.getElement(p.element)) - value) > 1e-7:
                return []
        except Exception:
            return []
    return [f"the {noun} is {value:g} mm now; enter the new one"] if picks["faces"] else []


class ResizeBlendPanel(DirectPanel):
    NAME = "Resize Blend"
    TYPES = (("Resize Blend", df.ResizeBlend),)
    STEPS = (_faces(section="Blend Face", rule=False, cue="Select face of an edge blend"),)
    FIELDS = (Field("Radius", "Radius", "length", 5.0, "Radius"),)
    SEED = "Radius", _radius

    def extra_problems(self, params, picks):
        return _unchanged(self, picks, params["Radius"], "Radius", _radius, "radius")


class DeleteFacePanel(DirectPanel):
    NAME = "Delete Face"
    TYPES = (("Delete Face", df.DeleteFace),)
    STEPS = (_faces(section="Face", cue="Select the faces of a hole, blend, pocket or boss to remove"),)


class DivideFacePanel(DirectPanel):
    NAME = "Divide Face"
    TYPES = (("Divide Face", df.DivideFace),)
    STEPS = (_faces(section="Faces to Divide", cue="Select face to divide"),
             Step("dividers", "Dividers", "Select Object", ("sketch", "edge", "datum", "face", "feature"),
                  "Dividing Objects", hint="Sketches and curves (projected along the face's normal), datum planes, "
                                           "faces", cue="Select sketch, curve, datum plane or face that divides it"))


class EmbossPanel(DirectPanel):
    NAME = "Emboss"
    TYPES = (("Emboss", df.Emboss),)
    STEPS = (Step("section", "Section", "Select Curve", CURVES, "Section",
                  hint="A closed sketch or closed edges", cue="Select closed sketch or curves to emboss"),
             _faces(section="Face to Emboss", rule=False, maximum=1, cue="Select face to emboss"))
    FIELDS = (Field("Height", "Distance", "distance", 2.0, "End Cap",
                    tip="Raised above the face (+), or recessed into it (-)"),
              Field("Draft", "Angle", "angle", 0.0, "Draft", low=-80.0, high=80.0,
                    tip="Draft of the side walls, on planar faces"))


class VariableBlendPanel(DirectPanel):
    NAME = "Variable Radius Blend"
    TYPES = (("Variable Radius Blend", df.VariableBlend),)
    STEPS = (Step("edges", None, "Select Edge", ("edge",), "Edge to Blend", rule="edge", default_rule="tangent",
                  cue="Select edge to blend"),)
    FIELDS = (Field("StartRadius", "Start Radius", "length", 1.0, "Radius"),
              Field("EndRadius", "End Radius", "length", 4.0, "Radius"),
              Field("Reversed", "Reverse Direction", "flag", False, "Radius", tip="Start at the other end"))
    NOT_OFFERED = (("radii at points between the ends", "FreeCAD's fillet takes a start and an end radius"),)


class TubePanel(DirectPanel):
    NAME = "Tube"
    TYPES = (("None", df.Tube), ("Unite", df.TubeInBody), ("Subtract", df.TubeInBody))
    TYPE_SECTION = "Boolean"
    STEPS = (Step("path", "Path", "Select Curve", CURVES, "Path", rule="edge", default_rule="tangent",
                  cue="Select the curves or sketch the tube follows"),
             Step("target", None, "Select Body", ("body", "feature", "face"), "Target", 1, 1,
                  hint="The part it is united with or subtracted from", cue="Select target body"))
    FIELDS = (Field("OuterDiameter", "Outer Diameter", "length", 10.0, "Cross Section"),
              Field("InnerDiameter", "Inner Diameter", "length", 0.0, "Cross Section", tip="0: a solid rod"))
    ONLY = {"target": ("Unite", "Subtract")}

    def __init__(self, feature=None, initial=None, context=None):
        super().__init__(feature=feature, initial=initial, context=context)
        if feature is not None and feature.Proxy.ELEMENTS:
            self.kind = feature.Boolean
            self.type_list.setCurrentIndex(self.type_list.findData(self.kind))
            self.type_list.setEnabled(True)
            self.type_list.model().item(0).setEnabled(False)      # a tube of its own is another feature
            self._show_type()
            self._refresh_blocks()

    def setup_feature(self, feature, picks, params):
        super().setup_feature(feature, picks, params)
        if feature.Proxy.ELEMENTS and feature.Boolean != self.kind:
            feature.Boolean = self.kind


class LawExtensionPanel(DirectPanel):
    NAME = "Law Extension"
    TYPES = (("Law Extension", df.LawExtension),)
    STEPS = (Step("curve", "Curve", "Select Curve", ("edge",), "Curve", 1, 1, cue="Select edge to extend from"),
             Step("face", "Face", "Select Face", ("face",), "Reference Face", 1, 1,
                  hint="The face the edge bounds; the angle is measured from it", cue="Select reference face"))
    FIELDS = (Field("StartLength", "Start Length", "length", 15.0, "Length Law"),
              Field("EndLength", "End Length", "length", 15.0, "Length Law"),
              Field("Angle", "Angle", "angle", 0.0, "Angle Law", tip="0: tangent to the face; 90: along its normal"),
              Field("Thickness", "Thickness", "length", 0.0, "Thicken", tip="0: a sheet"))


class DerivedCurvesPanel(DirectPanel):
    NAME = "Derived Curves"
    TYPES = (("Isoparametric Curve", df.IsoparametricCurve), ("Section Curve", df.SectionCurve),
             ("Project Curve", df.ProjectCurve))
    STEPS = (Step("curves", "Curves", "Select Curve", CURVES, "Curves to Project", cue="Select curves to project"),
             Step("faces", "Faces", "Select Face", ("face",), "Face", rule="face", cue="Select face"),
             Step("objects", "Objects", "Select Object", ("body", "feature", "face"), "Object to Section",
                  cue="Select object to section"),
             Step("planes", "Planes", "Select Plane", PLANE, "Section Plane", 0,
                  hint="Empty: parallel planes across the object", cue="Select planes (optional: parallel planes)"),
             Step("vector", "Vector", "Specify Vector", VECTOR, "Projection Direction", 0, 1,
                  hint="Empty: along the face's normal", cue="Specify the direction (optional: along the normal)"))
    FIELDS = (Field("Direction", "Direction", "choice", "U", "Isoparametric",
                    options=(("U", "U"), ("V", "V"), ("U and V", "U and V"))),
              Field("Axis", "Normal", "choice", "Z", "Section Plane",
                    options=(("X", "X"), ("Y", "Y"), ("Z", "Z")), tip="Of the parallel planes"),
              Field("Number", "Number", "integer", 5, "Number", low=1, high=200))
    _ISO, _SEC, _PRO = "Isoparametric Curve", "Section Curve", "Project Curve"
    ONLY = {"curves": (_PRO,), "faces": (_ISO, _PRO), "objects": (_SEC,), "planes": (_SEC,), "vector": (_PRO,),
            "Direction": (_ISO,), "Axis": (_SEC,), "Number": (_ISO, _SEC)}
    AXES = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0), "Z": App.Vector(0, 0, 1)}

    def params_from_feature(self, feature):
        out = super().params_from_feature(feature)
        if "Normal" in feature.PropertiesList:
            out["Axis"] = next((k for k, v in self.AXES.items() if (v - feature.Normal).Length < 1e-9), None)
        return out

    def apply_params(self, feature, params, picks):
        axis = self.AXES.get(params["Axis"])       # None: a normal of its own, kept
        if "Normal" in feature.PropertiesList and axis is not None and feature.Normal != axis:
            feature.Normal = axis
        return super().apply_params(feature, params, picks)

    def load(self, params):
        super().load(params)
        if params["Axis"] is None:
            self.fields["Axis"].setCurrentIndex(-1)


class ClothoidPanel(DirectPanel):
    NAME = "Clothoid"
    TYPES = (("Clothoid", df.Clothoid),)
    STEPS = (Step("plane", "Plane", "Specify Plane", PLANE, "Placement", 0, 1,
                  hint="Empty: the XY plane; move it with its Placement", cue="Specify plane (optional: XY)"),)
    FIELDS = (Field("Constant", "Clothoid Constant A", "length", 30.0, "Clothoid",
                    tip="Curvature = arc length / A²"),
              Field("ArcLength", "Arc Length", "distance", 40.0, "Clothoid"),
              Field("Offset", "Parallel Offset", "distance", 0.0, "Offset", tip="A parallel curve; 0: none"))


PANELS = {
    "NXStyle_PullFace": (PullFacePanel, "Pull planar faces in or out; the faces next to them extend or trim"),
    "NXStyle_OffsetRegion": (OffsetRegionPanel, "Offset faces, flat or curved, along their normals"),
    "NXStyle_MoveFace": (MoveFacePanel, "Move or turn faces, or all faces of a hole, pocket or boss, on the part"),
    "NXStyle_ReplaceFace": (ReplaceFacePanel, "Make faces lie on another planar face or a datum plane"),
    "NXStyle_ResizeHole": (ResizeFacePanel, "Give holes and bosses another diameter, all of equal radius at once if "
                                            "wanted"),
    "NXStyle_ResizeBlend": (ResizeBlendPanel, "Give edge blends another radius, also on an imported part"),
    "NXStyle_DeleteFace": (DeleteFacePanel, "Remove holes, blends, pockets or bosses; the faces around them close"),
    "NXStyle_MakeCoplanar": (MakeCoplanarPanel, "Move a planar face onto the plane of another"),
    "NXStyle_MakeCoaxial": (MakeCoaxialPanel, "Move a hole or boss onto the axis of another cylinder"),
    "NXStyle_DivideFace": (DivideFacePanel, "Divide faces with curves, sketches, datum planes or other faces"),
    "NXStyle_Emboss": (EmbossPanel, "Raise or recess a closed outline on a flat or curved face"),
    "NXStyle_VariableBlend": (VariableBlendPanel, "Blend edges with a radius that runs from one value to another"),
    "NXStyle_Tube": (TubePanel, "A round rod or pipe along curves: a new solid, united with or subtracted from a part"),
    "NXStyle_LawExtension": (LawExtensionPanel, "Extend a sheet from an edge, at an angle from its face, with a length "
                                                "that runs from one value to another"),
    "NXStyle_DerivedCurves": (DerivedCurvesPanel, "Isoparametric curves, section curves and projected curves"),
    "NXStyle_ClothoidCurve": (ClothoidPanel, "A clothoid (Euler spiral), with a parallel curve if wanted"),
}


def panel_for(obj):
    """The dialog that edits obj, or None."""
    if not df.is_direct(obj):
        return None
    return next((panel for panel, _tip in PANELS.values() if any(cls is type(obj.Proxy) for _t, cls in panel.TYPES)), None)


def editable(obj):
    return obj if panel_for(obj) is not None else None


def edit(obj):
    """Edit Parameters: reopen obj in its dialog; None when it is not ours or another dialog is open."""
    panel = panel_for(obj)
    if panel is None or Gui.Control.activeDialog():
        return None
    Gui.Selection.clearSelection()
    return start_panel(panel(feature=obj))


class DirectCommand(FeatureCommand):
    def GetResources(self):
        path = icon_theme.asset_path(self.pixmap_from)
        return {"MenuText": self.name, "ToolTip": self.tip, "Pixmap": str(path) if path else ""}


COMMANDS = {name: DirectCommand(panel.NAME, tip, name, panel) for name, (panel, tip) in PANELS.items()}
