# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's Pattern Feature and Mirror commands: Block UI dialogs over the host features.

One Pattern Feature dialog (Layout Linear/Circular) over PartDesign::LinearPattern /
PolarPattern, and one Mirror dialog (mode Feature/Body) over PartDesign::Mirrored /
Part::Mirroring, replacing the separate select-first buttons (gap analysis §3). Both are
command-then-select with NX collectors; a usable preselection is taken into them. Parameter
mapping and validation are pattern_core's, testable headless.

Layout/mode switch while creating: the preview feature is of the wrong host type, so it is
deleted and recreated inside the same open transaction (Cancel still leaves nothing, OK is
still one undo step). In Edit Parameters the layout/mode is fixed -- changing it would
replace the feature and break whatever references it; delete it and start the command again.

Mirror Body is honest about its host: Part::Mirroring sits outside the Body timeline, does
not fuse with the source Body and does not become its tip. The dialog says so.

Original layout and wording only; no Siemens assets, icons or text are copied.
"""

import FreeCAD as App
import FreeCADGui as Gui  # noqa: F401  (host surface the panels run against)

from . import feature_core as fc, pattern_core as core
from .block_ui import AngleField, LengthField
from .feature_ui import (CollectorSpec, FeatureCommand, FeaturePanel, make_pick, start_panel)
from .qt import QtWidgets


def editable(obj):
    """The pattern feature Edit Parameters reopens in the Pattern dialog for obj, else None."""
    return core.editable_pattern(obj)


def mirror_editable(obj):
    """The mirror feature Edit Parameters reopens in the Mirror dialog for obj, else None."""
    return core.editable_mirror(obj)


def _combo(items, name, label):
    combo = QtWidgets.QComboBox()
    combo.setObjectName(name)
    combo.setAccessibleName(label)
    for key, text in items:
        combo.addItem(text, key)
    return combo


def _set_combo(combo, key):
    combo.setCurrentIndex(max(combo.findData(key), 0))


def origin_axis_link(body, role):
    """(origin axis object, ['']) for role ('X_Axis'/'Z_Axis') in body's Origin, or None."""
    origin = getattr(body, "Origin", None) if body is not None else None
    for feat in getattr(origin, "OriginFeatures", None) or []:
        try:
            if getattr(feat, "Role", None) == role or getattr(feat, "Name", "") == role:
                return feat, [""]
        except Exception:
            continue
    return None


class _TypeSwitchPanel(FeaturePanel):
    """A panel whose Layout/Mode choice decides the host feature type.

    FeaturePanel creates the preview feature once; here a type change while creating deletes
    the preview and recreates it of the new type within the same transaction.
    """

    def desired_type(self, params):
        raise NotImplementedError

    def _ensure_feature(self, params):
        f = self.feature()
        if f is not None and getattr(f, "TypeId", None) != self.desired_type(params):
            if self.edit:
                raise ValueError(f"{self.NAME}: the type of an existing feature cannot be "
                                 "changed here; delete it and start the command again")
            try:
                self.doc.removeObject(f.Name)
            except Exception:
                pass
            self.feature_name = None
            self.state = None
        return super()._ensure_feature(params)


class PatternPanel(_TypeSwitchPanel):
    NAME = "Pattern Feature"
    CORE = core.PATTERN
    FEATURE_NAME = "PatternFeature"
    EDITABLE_TYPES = tuple(core.FEATURE_TYPES.values())
    APPLY_CLEARS = ("originals", "direction", "direction2", "axis")

    def __init__(self, feature=None, initial=None, context=None, layout=None):
        self._preset_layout = layout
        super().__init__(feature=feature, initial=initial, context=context)

    def collectors(self):
        return [
            CollectorSpec("originals", "Select Feature", ("feature",),
                          hint="The feature(s) to repeat, in one Body"),
            CollectorSpec("direction", "Specify Direction", ("edge", "datum"),
                          minimum=0, maximum=1,
                          hint="A straight edge or datum line; empty uses the Body X axis"),
            CollectorSpec("direction2", "Specify Direction 2", ("edge", "datum"),
                          minimum=0, maximum=1,
                          hint="A straight edge or datum line; empty uses the Body Y axis"),
            CollectorSpec("axis", "Specify Axis", ("edge", "datum"),
                          minimum=0, maximum=1,
                          hint="A straight/circular edge or datum line; empty uses the Body Z axis"),
        ]

    def build_form(self, dlg):
        section = dlg.add_section("Layout")
        self.layout_combo = _combo(core.LAYOUTS, "nxPatternLayout", "Layout")
        if self._preset_layout:
            _set_combo(self.layout_combo, self._preset_layout)
        if self.edit:
            self.layout_combo.setEnabled(False)
            self.layout_combo.setToolTip("The layout of an existing pattern is fixed here; "
                                         "delete it and start Pattern Feature again to change it")
        self.layout_combo.activated.connect(lambda _i: self._changed())
        section.add_row("Layout", self.layout_combo)

        section = dlg.add_section("Selection")
        self.collector_block(section, "originals")
        self.collector_block(section, "direction")
        self.collector_block(section, "direction2")
        self.collector_block(section, "axis")

        section = dlg.add_section("Dimensions")
        self._dim_section = section
        self.count = QtWidgets.QSpinBox()
        self.count.setObjectName("nxPatternCount")
        self.count.setAccessibleName("Count")
        self.count.setRange(2, 999)
        self.count.valueChanged.connect(lambda _v: self._changed())
        section.add_row("Count", self.count)
        self.spacing_mode = _combo(core.SPACING_MODES, "nxSpacingMode", "Spacing")
        self.spacing_mode.activated.connect(lambda _i: self._changed())
        section.add_row("Spacing", self.spacing_mode)
        self.length = LengthField("nxPatternLength", minimum=0.0)
        section.add_row("Overall Length", self.length)
        self.pitch = LengthField("nxPatternPitch", minimum=0.0)
        section.add_row("Pitch", self.pitch)
        self.angle_mode = _combo(core.ANGLE_MODES, "nxAngleMode", "Angle")
        self.angle_mode.activated.connect(lambda _i: self._changed())
        section.add_row("Angle", self.angle_mode)
        self.angle = AngleField("nxPatternAngle", maximum=360.0)
        section.add_row("Total Angle", self.angle)
        self.angle_pitch = AngleField("nxPatternAnglePitch", maximum=360.0)
        section.add_row("Pitch Angle", self.angle_pitch)
        self.reversed = QtWidgets.QCheckBox("Reverse Direction")
        self.reversed.setObjectName("nxPatternReversed")
        self.reversed.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.reversed)
        self.second = QtWidgets.QCheckBox("Use Direction 2")
        self.second.setObjectName("nxPatternSecond")
        self.second.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.second)
        self.count2 = QtWidgets.QSpinBox()
        self.count2.setObjectName("nxPatternCount2")
        self.count2.setAccessibleName("Direction 2 Count")
        self.count2.setRange(2, 999)
        self.count2.valueChanged.connect(lambda _v: self._changed())
        section.add_row("Count 2", self.count2)
        self.spacing_mode2 = _combo(core.SPACING_MODES, "nxSpacingMode2", "Direction 2 Spacing")
        self.spacing_mode2.activated.connect(lambda _i: self._changed())
        section.add_row("Spacing 2", self.spacing_mode2)
        self.length2 = LengthField("nxPatternLength2", minimum=0.0)
        section.add_row("Overall Length 2", self.length2)
        self.pitch2 = LengthField("nxPatternPitch2", minimum=0.0)
        section.add_row("Pitch 2", self.pitch2)
        self.reversed2 = QtWidgets.QCheckBox("Reverse Direction 2")
        self.reversed2.setObjectName("nxPatternReversed2")
        self.reversed2.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.reversed2)
        for field in (self.length, self.pitch, self.length2, self.pitch2):
            field.changed.connect(self._changed)
        for field in (self.angle, self.angle_pitch):
            field.valueChanged.connect(lambda _v: self._changed())

    # ------------------------------------------------------------ values
    def load(self, params):
        if self._preset_layout and not self.edit:
            params = dict(params, layout=self._preset_layout)
        _set_combo(self.layout_combo, params["layout"])
        self.count.setValue(int(params["count"]))
        _set_combo(self.spacing_mode, params["spacing_mode"])
        self.length.set_value_mm(params["length"])
        self.pitch.set_value_mm(params["pitch"])
        _set_combo(self.angle_mode, params["angle_mode"])
        self.angle.setValue(params["angle"])
        self.angle_pitch.setValue(params["angle_pitch"])
        self.reversed.setChecked(bool(params["reversed"]))
        self.second.setChecked(bool(params["second"]))
        self.count2.setValue(int(params["count2"]))
        _set_combo(self.spacing_mode2, params["spacing_mode2"])
        self.length2.set_value_mm(params["length2"])
        self.pitch2.set_value_mm(params["pitch2"])
        self.reversed2.setChecked(bool(params["reversed2"]))
        self._sync_reference_pick()
        self._refresh_rows()

    def values(self):
        return {
            "layout": self.layout_combo.currentData(),
            "count": int(self.count.value()),
            "spacing_mode": self.spacing_mode.currentData(),
            "length": self.length.value_mm(),
            "pitch": self.pitch.value_mm(),
            "angle_mode": self.angle_mode.currentData(),
            "angle": float(self.angle.value()),
            "angle_pitch": float(self.angle_pitch.value()),
            "reversed": self.reversed.isChecked(),
            "second": self.second.isChecked(),
            "count2": int(self.count2.value()),
            "spacing_mode2": self.spacing_mode2.currentData(),
            "length2": self.length2.value_mm(),
            "pitch2": self.pitch2.value_mm(),
            "reversed2": self.reversed2.isChecked(),
        }

    def _sync_reference_pick(self):
        """The direction/axis pick follows the layout, so switching keeps the reference."""
        want, other = ("direction", "axis") if self.layout_combo.currentData() == "linear" \
            else ("axis", "direction")
        if self.picks[other] and not self.picks[want]:
            self.picks[want], self.picks[other] = self.picks[other], []

    def _refresh_rows(self):
        linear = self.layout_combo.currentData() == "linear"
        self.blocks["direction"].setVisible(linear)
        self.blocks["axis"].setVisible(not linear)
        section = self._dim_section
        section.set_row_visible(self.spacing_mode, linear)
        section.set_row_visible(self.length, linear and self.spacing_mode.currentData() == "overall")
        section.set_row_visible(self.pitch, linear and self.spacing_mode.currentData() == "pitch")
        section.set_row_visible(self.angle_mode, not linear)
        section.set_row_visible(self.angle, not linear and self.angle_mode.currentData() == "total")
        section.set_row_visible(self.angle_pitch,
                                not linear and self.angle_mode.currentData() == "pitch")
        grid = linear and self.second.isChecked()
        self.second.setVisible(linear)
        self.blocks["direction2"].setVisible(grid)
        section.set_row_visible(self.count2, grid)
        section.set_row_visible(self.spacing_mode2, grid)
        section.set_row_visible(self.length2, grid and self.spacing_mode2.currentData() == "overall")
        section.set_row_visible(self.pitch2, grid and self.spacing_mode2.currentData() == "pitch")
        self.reversed2.setVisible(grid)

    def _changed(self):
        self._sync_reference_pick()
        self._refresh_rows()
        super()._changed()

    # ------------------------------------------------------------ host mapping
    def desired_type(self, params):
        return core.FEATURE_TYPES[params["layout"]]

    def create_feature(self, body, params, picks):
        return body.newObject(self.desired_type(params), self.FEATURE_NAME)

    def _reference_link(self, params, picks):
        key = "direction" if params["layout"] == "linear" else "axis"
        if picks[key]:
            return fc.ref_link(picks[key][0])
        role = "X_Axis" if params["layout"] == "linear" else "Z_Axis"
        return origin_axis_link(self.body(), role)

    def _second_link(self, params, picks):
        if params["layout"] != "linear" or not params["second"]:
            return None
        return fc.ref_link(picks["direction2"][0]) if picks["direction2"] else origin_axis_link(self.body(), "Y_Axis")

    @staticmethod
    def _direction_keys(params):
        if params["layout"] != "linear":
            return ["axis"]
        return ["direction", "direction2"] if params["second"] else ["direction"]

    def apply_params(self, feature, params, picks):
        link = self._reference_link(params, picks)
        if link is None:
            raise ValueError("no direction/axis reference and the Body has no origin axis: "
                             "pick a straight edge or datum line")
        link2 = self._second_link(params, picks)
        if link2 is None and params["layout"] == "linear" and params["second"]:
            raise ValueError("no second direction and the Body has no origin axis: "
                             "pick a straight edge or datum line for Direction 2")
        return core.apply_pattern(feature, params,
                                  originals=[p.leaf for p in picks["originals"]],
                                  direction_link=link, direction2_link=link2)

    def extra_problems(self, params, picks):
        problems = []
        bodies = {p.owner for p in picks["originals"] if p.owner}
        for pick in [p for key in self._direction_keys(params) for p in picks[key]]:
            if getattr(pick.leaf, "TypeId", "").endswith("::Plane"):
                problems.append(f"{pick.label} is a plane; Pattern takes a direction/axis "
                                "edge or datum line")
            if pick.owner and bodies and pick.owner not in bodies:
                problems.append(f"the direction/axis is in {pick.owner}, the features are in "
                                f"{sorted(bodies)[0]}: Pattern works in one Body")
        if params["layout"] == "linear" and params["second"]:
            first, second = self._reference_link(params, picks), self._second_link(params, picks)
            if first is not None and second is not None and first[0] is second[0] and list(first[1]) == list(second[1]):
                problems.append("Direction 2 is the same line as Direction 1: pick another one")
        return problems

    def result_warnings(self, feature, params, picks):
        used = {"direction": "X", "direction2": "Y", "axis": "Z"}
        return [f"no direction/axis picked{' for Direction 2' if key == 'direction2' else ''}: the Body "
                f"{used[key]} axis is used" for key in self._direction_keys(params) if not picks[key]]

    def params_from_feature(self, feature):
        return core.params_from_feature(feature)

    def picks_from_feature(self, feature):
        doc = self.doc.Name if self.doc is not None else ""
        out = {"originals": [p for p in (make_pick(doc, o, "")
                                         for o in getattr(feature, "Originals", []) or [])
                             if p is not None]}
        key = "axis" if getattr(feature, "TypeId", "").endswith("PolarPattern") else "direction"
        link = getattr(feature, "Axis" if key == "axis" else "Direction", None)
        out[key] = [p for p in (make_pick(doc, obj, sub) for obj, sub in fc.link_picks(link))
                    if p is not None]
        if key == "direction" and core.params_from_feature(feature)["second"]:
            out["direction2"] = [p for p in (make_pick(doc, obj, sub)
                                             for obj, sub in fc.link_picks(feature.Direction2)) if p is not None]
        return out


def _vec(x, y, z):
    try:
        return App.Vector(x, y, z)
    except Exception:
        return (x, y, z)


def _shape_frame(obj):
    """The placement taking obj.Shape's coordinates to the document's: that of what holds obj (a feature's
    Body, a moved Part). None when there is nothing to apply."""
    try:
        frame = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
        return None if frame.isIdentity() else frame
    except Exception:
        return None


def plane_of_pick(pick):
    """(normal, base) host vectors in the document's coordinates for a face/datum-plane/sketch pick, or None."""
    leaf, element = pick.leaf, pick.element
    try:
        if element.startswith("Face"):
            surface = leaf.Shape.getElement(element).Surface
            axis, pos = surface.Axis, surface.Position
            frame = _shape_frame(leaf)
            if frame is not None:
                axis, pos = frame.Rotation.multVec(axis), frame.multVec(pos)
            return _vec(axis.x, axis.y, axis.z), _vec(pos.x, pos.y, pos.z)
        placement = leaf.getGlobalPlacement() if hasattr(leaf, "getGlobalPlacement") \
            else leaf.Placement
        normal = placement.Rotation.multVec(_vec(0.0, 0.0, 1.0))
        base = placement.Base
        return _vec(normal.x, normal.y, normal.z), _vec(base.x, base.y, base.z)
    except Exception:
        return None


class MirrorPanel(_TypeSwitchPanel):
    NAME = "Mirror Feature"
    CORE = core.MIRROR
    FEATURE_NAME = "MirrorFeature"
    EDITABLE_TYPES = tuple(core.MIRROR_FEATURE_TYPES.values())
    APPLY_CLEARS = ("originals", "plane")

    def __init__(self, feature=None, initial=None, context=None, mode=None):
        self._preset_mode = mode
        super().__init__(feature=feature, initial=initial, context=context)

    def collectors(self):
        return [
            CollectorSpec("originals", "Select Feature", ("feature", "body"),
                          hint="Feature mode: feature(s) in one Body. Body modes: one body/feature"),
            CollectorSpec("plane", "Specify Plane", ("face", "datum", "sketch"),
                          minimum=0, maximum=1,
                          hint="A planar face, datum plane or sketch plane"),
        ]

    def build_form(self, dlg):
        section = dlg.add_section("Type")
        self.mode_combo = _combo(core.MIRROR_MODES, "nxMirrorMode", "Mode")
        if self._preset_mode:
            _set_combo(self.mode_combo, self._preset_mode)
        if self.edit:
            self.mode_combo.setEnabled(False)
            self.mode_combo.setToolTip("The mode of an existing mirror is fixed here; "
                                       "delete it and start Mirror again to change it")
        self.mode_combo.activated.connect(lambda _i: self._changed())
        section.add_row("Mode", self.mode_combo)
        self.mode_note = QtWidgets.QLabel("", section)
        self.mode_note.setObjectName("nxMirrorModeNote")
        self.mode_note.setWordWrap(True)
        section.add_widget(self.mode_note)

        section = dlg.add_section("Selection")
        self.collector_block(section, "originals")
        self.collector_block(section, "plane")

    # ------------------------------------------------------------ values
    def _mode(self):
        return self.mode_combo.currentData() if hasattr(self, "mode_combo") else "feature"

    def cue_text(self):
        if self._mode() != "body" or not self.open:
            return super().cue_text()
        from . import selection_core
        key = self.active or "originals"
        count = len(self.picks.get(key, []))
        complete = bool(self.picks.get("originals")) and bool(self.picks.get("plane"))
        return selection_core.cue_for("Mirror Body", key, count, 1,
                                      ready=complete and self.error is None,
                                      error=self.error if complete and self.error else "")

    def load(self, params):
        if self._preset_mode and not self.edit:
            params = dict(params, mode=self._preset_mode)
        _set_combo(self.mode_combo, params["mode"])
        self._carried = (tuple(params["normal"]), tuple(params["base"]))
        self._refresh_rows()

    def values(self):
        normal, base = getattr(self, "_carried", (core.MIRROR_DEFAULTS["normal"],
                                                  core.MIRROR_DEFAULTS["base"]))
        return {"mode": self._mode(), "normal": normal, "base": base}

    def _refresh_rows(self):
        body = self._mode() == "body"
        self.blocks["originals"].button.setText("Select Feature" if self._mode() == "feature" else "Select Body")
        self.mode_note.setText(
            "Body in Place adds the mirror image of the whole body to the body itself, as one feature."
            if self._mode() == "united" else
            "Mirror Body creates a mirrored copy outside the Body timeline: it does not fuse "
            "with the source Body or become its tip." if body else
            "Mirror Feature mirrors feature(s) inside their Body timeline.")

    def _changed(self):
        self._refresh_rows()
        super()._changed()

    def _verdict_for(self, key, pick):
        if key == "originals":
            if self._mode() == "feature" and pick.kind == "body":
                return False, ("Mirror Feature takes features; switch Mode to Body to mirror "
                               f"{pick.label} whole")
            if self._mode() != "feature" and self.picks["originals"] \
                    and not any(p.key == pick.key for p in self.picks["originals"]):
                return False, "Mirror Body takes one body (or one solid feature) as its source"
        return super()._verdict_for(key, pick)

    # ------------------------------------------------------------ host mapping
    def desired_type(self, params):
        return core.MIRROR_FEATURE_TYPES[params["mode"]]

    def create_feature(self, body, params, picks):
        if params["mode"] == "body":
            return self.doc.addObject("Part::Mirroring", "MirrorBody")
        return body.newObject("PartDesign::Mirrored", self.FEATURE_NAME)

    def _ensure_feature(self, params):
        # Mirror Body's source need not be in a Body at all, so the base class's
        # body requirement does not apply to it.
        if params["mode"] == "body" and self.feature() is None:
            f = self.create_feature(None, params, self.picks)
            self.feature_name = f.Name
            return f
        return super()._ensure_feature(params)

    def apply_params(self, feature, params, picks):
        if params["mode"] != "body":
            return core.apply_mirror(feature, params,
                                     originals=[p.leaf for p in picks["originals"]],
                                     plane_link=fc.ref_link(picks["plane"][0])
                                     if picks["plane"] else None)
        if picks["plane"]:
            got = plane_of_pick(picks["plane"][0])
            if got is None:
                raise ValueError(f"cannot read a plane from {picks['plane'][0].label}: "
                                 "pick a planar face or datum plane")
            normal, base = got
            # Part::Mirroring mirrors the source's shape as it stands in its own coordinates: give it the
            # plane there, and put the copy where the source is
            frame = _shape_frame(picks["originals"][0].leaf)
            if frame is not None:
                back = frame.inverse()
                normal, base = back.Rotation.multVec(normal), back.multVec(base)
                feature.Placement = frame
        else:
            normal = _vec(*params["normal"])
            base = _vec(*params["base"])
        return core.apply_mirror(feature, params, source=picks["originals"][0].leaf,
                                 normal=normal, base=base)

    def extra_problems(self, params, picks):
        problems = []
        if params["mode"] != "feature" and len(picks["originals"]) > 1:
            problems.append("Mirror Body takes one source body/feature")
        for pick in picks["plane"]:
            if getattr(pick.leaf, "TypeId", "").endswith("::Line"):
                problems.append(f"{pick.label} is a line; Mirror takes a plane")
        if not picks["plane"] and not (self.edit and params["mode"] == "body"):
            # Editing a Mirror Body may leave the collector empty: Normal/Base are carried
            # in the params. Every other case needs an explicit plane pick.
            problems.append("Specify Plane is required: pick a planar face or datum plane")
        return problems

    def result_warnings(self, feature, params, picks):
        if params["mode"] == "body":
            return ["Mirror Body is outside the Body timeline: it does not fuse with, or "
                    "become the tip of, the source Body"]
        return []

    def params_from_feature(self, feature):
        return core.params_from_mirror_feature(feature)

    def picks_from_feature(self, feature):
        doc = self.doc.Name if self.doc is not None else ""
        if getattr(feature, "TypeId", "") == "Part::Mirroring":
            source = getattr(feature, "Source", None)
            if isinstance(source, (list, tuple)):
                source = source[0] if source else None
            pick = make_pick(doc, source, "") if source is not None else None
            return {"originals": [pick] if pick is not None else [], "plane": []}
        out = {"originals": [p for p in (make_pick(doc, o, "")
                                         for o in getattr(feature, "Originals", []) or [])
                             if p is not None]}
        if core.params_from_mirror_feature(feature)["mode"] == "united":
            body = feature.getParentGeoFeatureGroup()    # the whole body is the source; no feature is listed
            pick = make_pick(doc, body, "") if body is not None else None
            out["originals"] = [pick] if pick is not None else []
        out["plane"] = [p for p in (make_pick(doc, obj, sub)
                                    for obj, sub in fc.link_picks(
                                        getattr(feature, "MirrorPlane", None)))
                        if p is not None]
        return out


def start_pattern(layout=None, feature=None):
    """Open the unified Pattern Feature dialog (layout preselected), or edit a pattern."""
    return start_panel(PatternPanel(feature=feature, layout=layout))


def start_mirror(mode=None, feature=None):
    """Open the Mirror dialog (mode preselected), or edit a mirror feature/body."""
    return start_panel(MirrorPanel(feature=feature, mode=mode))


COMMANDS = {
    "NXStyle_PatternFeature": FeatureCommand(
        "Pattern Feature", "Pattern Feature: repeat feature(s) linearly or circularly",
        "PartDesign_LinearPattern", lambda: PatternPanel()),
    # The ribbon keeps a Circular Pattern entry (tutorial replay clicks it); it opens the
    # same unified dialog with Layout preselected Circular, as NX's one command would.
    "NXStyle_PatternCircular": FeatureCommand(
        "Circular Pattern", "Circular Pattern: Pattern Feature with Circular layout",
        "PartDesign_PolarPattern", lambda: PatternPanel(layout="circular")),
    "NXStyle_MirrorFeature": FeatureCommand(
        "Mirror Feature", "Mirror Feature: mirror feature(s) or a body about a plane",
        "PartDesign_Mirrored", lambda: MirrorPanel()),
    "NXStyle_MirrorBody": FeatureCommand(
        "Mirror Body", "Mirror Body: Mirror with Body mode preselected",
        "Part_Mirroring", lambda: MirrorPanel(mode="body")),
}
