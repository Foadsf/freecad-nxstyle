# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's Edge Blend, Chamfer, Draft and Shell commands: Block UI dialogs (block_ui) over
the PartDesign dressup features, on the shared session in feature_ui.

One dialog per command, as NX has it — the collector stage collector_ui.EdgeBlend used
to hand over to FreeCAD's Fillet dialog is superseded by EdgeBlendPanel here (the parent
integration swaps the NXStyle_EdgeBlend command over; collector_ui keeps the chain
helpers feature_ui reuses). Commands open command-then-select; a usable preselection is
taken into the collectors, edge collectors carry the Curve Rule (Tangent by default, as
in NX). Edit Parameters reopens the same dialog with the feature's collectors and values.
Parameter mapping and validation are dressup_core's, testable headless.

NX options with no PartDesign equivalent are listed in each dialog as not offered
(dressup_core.NOT_OFFERED), never shown as dead controls: variable radius shows its
start/end fields but names itself unsupported in the dialog when the host Fillet has no
such properties, and Shell's Join/Mode choices are the host feature's own enumerations,
disabled until a host feature proves it has them. Exact NX section order/naming beyond
the gap analysis is low-confidence and follows the existing NXStyle dialogs.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import dressup_core as core
from .block_ui import AngleField, LengthField
from .feature_core import enumerations, link_picks
from .feature_ui import (CollectorSpec, FeatureCommand, FeaturePanel, make_pick,
                         start_panel)
from .qt import QtWidgets


def editable(obj):
    """(command_key, obj) when Edit Parameters reopens obj in an NX dressup dialog."""
    return core.editable(obj)


def _combo(name, label, options):
    combo = QtWidgets.QComboBox()
    combo.setObjectName(name)
    combo.setAccessibleName(label)
    for key, text in options:
        combo.addItem(text, key)
    return combo


def _set_combo(combo, key):
    i = combo.findData(key)
    combo.setCurrentIndex(i if i >= 0 else 0)


def _checkbox(name, text, tip=""):
    box = QtWidgets.QCheckBox(text)
    box.setObjectName(name)
    if tip:
        box.setToolTip(tip)
    return box


class _DressupPanel(FeaturePanel):
    """Shared dressup behaviour; subclasses supply collectors and dialog rows."""

    COMMAND = None
    MAIN = None                  # main collector key (edges/faces)
    APPLY_CLEARS = None          # Apply commits and stays, collectors emptied for the next

    @property
    def CORE(self):              # noqa: N802 - feature_ui's hook name
        return core.CORES[self.COMMAND]

    def apply_params(self, feature, params, picks):
        return core.apply_to_feature(self.COMMAND, feature, params, picks)

    def params_from_feature(self, feature):
        return core.params_from_feature(self.COMMAND, feature)

    def picks_from_feature(self, feature):
        doc = getattr(getattr(feature, "Document", None), "Name", "")
        out = {}
        for key, prop in core.PICK_PROPERTIES[self.COMMAND].items():
            picks = [make_pick(doc, obj, sub)
                     for obj, sub in link_picks(getattr(feature, prop, None))]
            out[key] = [p for p in picks if p is not None]
        return out

    def _verdict_for(self, key, pick):
        ok, why = super()._verdict_for(key, pick)
        if ok and key == self.MAIN and pick.body is None:
            return False, (f"{self.NAME} works on the edges/faces of a body; "
                           f"{pick.label} is not in one (a Part workbench solid: "
                           f"use the Part workbench's own dressup)")
        return ok, why

    def extra_problems(self, params, picks):
        problems = []
        main = picks.get(self.MAIN) or []
        leaves = {id(p.leaf) for p in main if p.leaf is not None}
        if len(leaves) > 1:
            problems.append(f"the picked {self.MAIN} sit on more than one feature; "
                            "pick them on the body's current tip")
        editing = self.feature() if self.edit else None
        if editing is not None and any(p.leaf is editing for p in main):
            problems.append(f"the picked {self.MAIN} are on the feature being edited; "
                            "pick them on the feature before it")
        owners = {p.owner for group in picks.values() for p in group if p.owner}
        if len(owners) > 1:
            problems.append(f"{self.NAME} works on one body; the picks span "
                            f"{', '.join(sorted(owners))}")
        return problems

    def _wire(self, *fields):
        for field in fields:
            if isinstance(field, LengthField):
                field.changed.connect(self._changed)
            elif isinstance(field, AngleField):
                field.valueChanged.connect(lambda _v: self._changed())
            elif isinstance(field, QtWidgets.QComboBox):
                field.activated.connect(lambda _i: self._changed())
            elif isinstance(field, QtWidgets.QCheckBox):
                field.toggled.connect(lambda _on: self._changed())


class _EdgePanel(_DressupPanel):
    """Edge Blend and Chamfer share the edge collector and the Use All Edges toggle."""

    MAIN = "edges"

    def collectors(self):
        return [CollectorSpec("edges", "Select Edge", ["edge"], minimum=1, rule=True,
                              default_rule="tangent",
                              hint="Tangent Curves adds a smooth chain from one pick, "
                                   "as NX's Curve Rule does")]

    def _use_all_box(self, section):
        self.use_all = _checkbox(
            "nxUseAllEdges", "Use All Edges",
            "Work on every edge of the body (newer FreeCAD hosts); one picked edge "
            "still identifies the body, and the status line names it when this "
            "FreeCAD has no such property")
        section.add_widget(self.use_all)
        self._wire(self.use_all)
        return self.use_all

    def _sync_minimum(self):
        # With Use All Edges the collector may be empty in Edit Parameters (the
        # existing Base stands); creating still needs a pick to find the body,
        # which the session's own error then names.
        if hasattr(self, "use_all") and "edges" in self.specs:
            self.specs["edges"].minimum = 0 if self.use_all.isChecked() else 1

    def _changed(self):
        self._sync_minimum()
        super()._changed()

    def load(self, params):
        self.use_all.setChecked(bool(params["use_all_edges"]))
        self._sync_minimum()


class EdgeBlendPanel(_EdgePanel):
    NAME = "Edge Blend"
    COMMAND = "blend"
    FEATURE_TYPE = "PartDesign::Fillet"
    FEATURE_NAME = "EdgeBlend"
    EDITABLE_TYPES = (FEATURE_TYPE,)

    def build_form(self, dlg):
        section = dlg.add_section("Edge to Blend")
        self.collector_block(section, "edges")
        self._use_all_box(section)
        section = dlg.add_section("Radius")
        self.radius_type = _combo("nxBlendRadiusType", "Radius Type", core.RADIUS_TYPES)
        section.add_row("Radius Type", self.radius_type)
        self.radius = LengthField("nxBlendRadius", minimum=0.0)
        section.add_row("Radius", self.radius)
        self.start_radius = LengthField("nxBlendStartRadius", minimum=0.0)
        section.add_row("Start Radius", self.start_radius)
        self.end_radius = LengthField("nxBlendEndRadius", minimum=0.0)
        section.add_row("End Radius", self.end_radius)
        self.variable_note = QtWidgets.QLabel(
            "Variable radius is not offered on this FreeCAD: its Fillet has no "
            "start/end radius properties, so the start radius is applied as a "
            "constant Radius (see the status line).")
        self.variable_note.setObjectName("nxBlendVariableNote")
        self.variable_note.setWordWrap(True)
        self.variable_note.setVisible(False)
        section.add_widget(self.variable_note)
        self._radius_section = section
        self._wire(self.radius_type, self.radius, self.start_radius, self.end_radius)

    def load(self, params):
        super().load(params)
        _set_combo(self.radius_type, params["radius_type"])
        self.radius.set_value_mm(params["radius"])
        self.start_radius.set_value_mm(params["start_radius"])
        self.end_radius.set_value_mm(params["end_radius"])
        self._refresh_rows()

    def values(self):
        return {"radius_type": self.radius_type.currentData(),
                "radius": self.radius.value_mm(),
                "start_radius": self.start_radius.value_mm(),
                "end_radius": self.end_radius.value_mm(),
                "use_all_edges": self.use_all.isChecked()}

    def _refresh_rows(self):
        variable = self.radius_type.currentData() == "variable"
        self._radius_section.set_row_visible(self.radius, not variable)
        self._radius_section.set_row_visible(self.start_radius, variable)
        self._radius_section.set_row_visible(self.end_radius, variable)
        if not variable:
            self.variable_note.setVisible(False)

    def _changed(self):
        self._refresh_rows()
        super()._changed()

    def apply_params(self, feature, params, picks):
        skipped = super().apply_params(feature, params, picks)
        unsupported = any(name == "Variable radius" for name, _why in skipped)
        # Named in the dialog, fields left editable: the start radius is the
        # constant Radius actually applied, so it must stay changeable here.
        self.variable_note.setVisible(unsupported)
        return skipped


class ChamferPanel(_EdgePanel):
    NAME = "Chamfer"
    COMMAND = "chamfer"
    FEATURE_TYPE = "PartDesign::Chamfer"
    FEATURE_NAME = "Chamfer"
    EDITABLE_TYPES = (FEATURE_TYPE,)

    def build_form(self, dlg):
        section = dlg.add_section("Edge to Chamfer")
        self.collector_block(section, "edges")
        self._use_all_box(section)
        section = dlg.add_section("Chamfer")
        self.chamfer_type = _combo("nxChamferType", "Chamfer Type", core.CHAMFER_TYPES)
        section.add_row("Chamfer Type", self.chamfer_type)
        self.distance = LengthField("nxChamferDistance", minimum=0.0)
        section.add_row("Distance", self.distance)
        self.distance2 = LengthField("nxChamferDistance2", minimum=0.0)
        section.add_row("Distance 2", self.distance2)
        self.angle = AngleField("nxChamferAngle", minimum=0.0, maximum=90.0)
        section.add_row("Angle", self.angle)
        self.flip = _checkbox("nxChamferFlip", "Flip Direction",
                              "Swap which face each distance/angle is measured from")
        section.add_widget(self.flip)
        self._chamfer_section = section
        self._wire(self.chamfer_type, self.distance, self.distance2, self.angle, self.flip)

    def load(self, params):
        super().load(params)
        _set_combo(self.chamfer_type, params["chamfer_type"])
        self.distance.set_value_mm(params["distance"])
        self.distance2.set_value_mm(params["distance2"])
        self.angle.setValue(params["angle"])
        self.flip.setChecked(bool(params["flip"]))
        self._refresh_rows()

    def values(self):
        return {"chamfer_type": self.chamfer_type.currentData(),
                "distance": self.distance.value_mm(),
                "distance2": self.distance2.value_mm(),
                "angle": float(self.angle.value()),
                "flip": self.flip.isChecked(),
                "use_all_edges": self.use_all.isChecked()}

    def _refresh_rows(self):
        kind = self.chamfer_type.currentData()
        self._chamfer_section.set_row_visible(self.distance2, kind == "asymmetric")
        self._chamfer_section.set_row_visible(self.angle, kind == "offset_angle")
        self.flip.setVisible(kind != "symmetric")

    def _changed(self):
        self._refresh_rows()
        super()._changed()


class DraftPanel(_DressupPanel):
    NAME = "Draft"
    COMMAND = "draft"
    FEATURE_TYPE = "PartDesign::Draft"
    FEATURE_NAME = "Draft"
    EDITABLE_TYPES = (FEATURE_TYPE,)
    MAIN = "faces"

    def collectors(self):
        return [
            CollectorSpec("faces", "Select Face", ["face"], minimum=1, rule="face",
                          hint="The faces to draft. Face Rule: Tangent/Boss/Pocket/Blend "
                               "Faces add the whole set from one pick"),
            CollectorSpec("neutral", "Select Neutral Plane", ["face", "datum"],
                          minimum=1, maximum=1,
                          hint="A planar face or datum plane the draft is measured from"),
            CollectorSpec("pull", "Specify Vector", ["edge", "datum", "face"],
                          minimum=0, maximum=1,
                          hint="Pull direction: an edge, datum axis or face normal. "
                               "Empty pulls along the neutral plane's normal"),
        ]

    def build_form(self, dlg):
        section = dlg.add_section("Faces to Draft")
        self.collector_block(section, "faces")
        section = dlg.add_section("Neutral Plane")
        self.collector_block(section, "neutral")
        section = dlg.add_section("Pull Direction")
        self.collector_block(section, "pull")
        self.reversed = _checkbox("nxDraftReversed", "Reverse Direction",
                                  "Draft the other way from the pull direction")
        section.add_widget(self.reversed)
        section = dlg.add_section("Angle")
        self.angle = AngleField("nxDraftAngle", minimum=-90.0, maximum=90.0)
        section.add_row("Angle", self.angle)
        self._wire(self.reversed, self.angle)

    def load(self, params):
        self.angle.setValue(params["angle"])
        self.reversed.setChecked(bool(params["reversed"]))

    def values(self):
        return {"angle": float(self.angle.value()),
                "reversed": self.reversed.isChecked()}


class ShellPanel(_DressupPanel):
    NAME = "Shell"
    COMMAND = "shell"
    FEATURE_TYPE = "PartDesign::Thickness"
    FEATURE_NAME = "Shell"
    EDITABLE_TYPES = (FEATURE_TYPE,)
    MAIN = "faces"

    def collectors(self):
        return [CollectorSpec("faces", "Select Face", ["face"], minimum=1, rule="face",
                              hint="The faces to remove (the shell's openings). Face Rule: "
                                   "Tangent/Boss/Pocket/Blend Faces add the whole set")]

    def build_form(self, dlg):
        section = dlg.add_section("Faces to Remove")
        self.collector_block(section, "faces")
        section = dlg.add_section("Thickness")
        self.thickness = LengthField("nxShellThickness", minimum=0.0)
        section.add_row("Thickness", self.thickness)
        self.direction = _combo("nxShellDirection", "Direction", core.SHELL_DIRECTIONS)
        self.direction.setToolTip("Inside hollows into the part; Outside adds the "
                                  "wall outwards from the faces")
        section.add_row("Direction", self.direction)
        section = dlg.add_section("Shell Options")
        self.join = QtWidgets.QComboBox()
        self.join.setObjectName("nxShellJoin")
        self.join.setAccessibleName("Join")
        section.add_row("Join", self.join)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName("nxShellMode")
        self.mode.setAccessibleName("Mode")
        section.add_row("Mode", self.mode)
        self.intersection = _checkbox(
            "nxShellIntersection", "Intersection",
            "The host Thickness intersection flag; the status line names it when "
            "this FreeCAD has no such property")
        section.add_widget(self.intersection)
        self._join_wanted = self._mode_wanted = None
        self._fill_join_mode(self.feature())
        self._wire(self.thickness, self.direction, self.join, self.mode, self.intersection)

    def _fill_join_mode(self, feature, prefer_wanted=False):
        """Join/Mode choices are the host feature's own enumerations, nothing invented:
        disabled (host default) until a feature proves the property exists."""
        for combo, prop, wanted in ((self.join, "Join", self._join_wanted),
                                    (self.mode, "Mode", self._mode_wanted)):
            values = enumerations(feature, prop) if feature is not None else None
            # On load the feature's own value wins over whatever the combo was
            # populated with; afterwards the user's current choice wins.
            current = wanted if (prefer_wanted and wanted is not None) \
                else (combo.currentData() or wanted)
            combo.blockSignals(True)
            combo.clear()
            if values:
                for v in values:
                    combo.addItem(str(v), v)
                if current is not None and current not in values:
                    combo.addItem(f"{current} (current)", current)
                i = combo.findData(current)
                combo.setCurrentIndex(i if i >= 0 else 0)
                combo.setEnabled(True)
                combo.setToolTip("")
            else:
                combo.addItem("Host default", None)
                combo.setEnabled(False)
                combo.setToolTip(f"This FreeCAD's Thickness {prop} choices are not "
                                 "known until a shell exists; the host default stands")
            combo.blockSignals(False)

    def load(self, params):
        self.thickness.set_value_mm(params["thickness"])
        _set_combo(self.direction, params["direction"])
        self._join_wanted, self._mode_wanted = params.get("join"), params.get("mode")
        self.intersection.setChecked(bool(params["intersection"]))
        self._fill_join_mode(self.feature(), prefer_wanted=True)

    def values(self):
        return {"thickness": self.thickness.value_mm(),
                "direction": self.direction.currentData(),
                "join": self.join.currentData() or self._join_wanted,
                "mode": self.mode.currentData() or self._mode_wanted,
                "intersection": self.intersection.isChecked()}

    def apply_params(self, feature, params, picks):
        # Populate Join/Mode from this host's enumerations first; the values the
        # user then sees are what the next poll applies.
        self._fill_join_mode(feature)
        return super().apply_params(feature, params, picks)


PANELS = {"blend": EdgeBlendPanel, "chamfer": ChamferPanel,
          "draft": DraftPanel, "shell": ShellPanel}


def start(command, feature=None, initial=None):
    """Open a dressup dialog: command-then-select, or on an existing feature (edit)."""
    if App.ActiveDocument is None and feature is None:
        return None
    if Gui.Control.activeDialog():
        return None
    return start_panel(PANELS[command](feature=feature, initial=initial))


def start_edge_blend(feature=None, initial=None):
    return start("blend", feature=feature, initial=initial)


def start_chamfer(feature=None, initial=None):
    return start("chamfer", feature=feature, initial=initial)


def start_draft(feature=None, initial=None):
    return start("draft", feature=feature, initial=initial)


def start_shell(feature=None, initial=None):
    return start("shell", feature=feature, initial=initial)


def edit(obj):
    """Edit Parameters: reopen obj in its NX dressup dialog, or None when not ours."""
    found = editable(obj)
    return start(found[0], feature=found[1]) if found is not None else None


COMMANDS = {
    "NXStyle_EdgeBlend": FeatureCommand(
        "Edge Blend",
        "Round the edges of a body: collect edges (Tangent Curves adds a smooth "
        "chain from one pick), set the radius, preview, OK/Apply",
        "PartDesign_Fillet", lambda: EdgeBlendPanel()),
    "NXStyle_Chamfer": FeatureCommand(
        "Chamfer",
        "Chamfer the edges of a body: Symmetric, Asymmetric or Offset and Angle",
        "PartDesign_Chamfer", lambda: ChamferPanel()),
    "NXStyle_Draft": FeatureCommand(
        "Draft",
        "Draft faces from a neutral plane along a pull direction",
        "PartDesign_Draft", lambda: DraftPanel()),
    "NXStyle_Shell": FeatureCommand(
        "Shell",
        "Hollow a body to a wall thickness, removing the picked faces",
        "PartDesign_Thickness", lambda: ShellPanel()),
}
