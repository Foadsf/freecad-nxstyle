# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's Rib command: the Block UI dialog over a symmetric PartDesign::Pad named Rib.

Rib was missing entirely (gap analysis §3). PartDesign has no Rib feature; what it honours
exactly is the closed-profile case -- a Pad of the section sketch, Midplane so Length is the
full thickness centred on the sketch plane, TaperAngle as the draft, in the sketch's Body.
The Boolean is Unite only (a Pad adds to its Body) and the dialog names it as such. An open
profile, which NX would extend to the surrounding faces, is refused with the reason
(rib_core.profile_problem), never padded as-is. Parameter mapping is rib_core's.

Like Hole, Rib is sketch-first: start(sketch=...) on a validated section sketch, or
start(feature=...) from Edit Parameters on a Pad this command named Rib* (a plain Extrude
Pad is never claimed). Apply commits and stays with the same-sketch warning, as Hole does.

Original layout and wording only; no Siemens assets, icons or text are copied.
"""

import FreeCAD as App  # noqa: F401  (host surface the panel runs against)
import FreeCADGui as Gui  # noqa: F401

from . import rib_core as core
from .block_ui import AngleField, LengthField, SelectionBlock
from .feature_ui import FeatureCommand, FeaturePanel, body_of, selection_picks, start_panel
from .qt import QtWidgets


def editable(obj):
    """The Rib Pad Edit Parameters reopens in the NX dialog for obj, else None."""
    return core.editable(obj)


def section_records(sketch):
    """{edge name: (start key, end key)} for the sketch's profile edges, or {} unreadable.

    Endpoint keys are rounded coordinates, so coincident endpoints share a key and
    rib_core.profile_problem's closed-loop check can run headless on the result. A closed
    curve (full circle) has at most one vertex and closes itself.
    """
    records = {}
    try:
        edges = list(sketch.Shape.Edges)
    except Exception:
        return records
    for i, edge in enumerate(edges):
        try:
            points = [(round(v.Point.x, 6), round(v.Point.y, 6), round(v.Point.z, 6))
                      for v in edge.Vertexes]
        except Exception:
            continue
        if len(points) >= 2:
            records[f"Edge{i + 1}"] = (points[0], points[-1])
        else:
            key = points[0] if points else ("closed", i)
            records[f"Edge{i + 1}"] = (key, key)
    return records


def profile_problem(sketch):
    """Why this sketch cannot be a Rib section, or '' when it can."""
    if sketch is None:
        return "Rib needs a section sketch"
    records = section_records(sketch)
    if not records:
        return "the section sketch has no profile curves: draw a closed profile"
    return core.profile_problem(records)


class RibPanel(FeaturePanel):
    NAME = "Rib"
    CORE = core
    FEATURE_TYPE = core.FEATURE_TYPE
    FEATURE_NAME = core.FEATURE_NAME
    EDITABLE_TYPES = (core.FEATURE_TYPE,)
    APPLY_CLEARS = ()            # the section is the sketch; Apply warns instead (see apply)

    def __init__(self, sketch=None, feature=None):
        if sketch is None and feature is not None:
            profile = getattr(feature, "Profile", None)
            sketch = profile[0] if isinstance(profile, (list, tuple)) and profile else profile
        self.sketch = sketch
        super().__init__(feature=feature, initial=[], context={"sketch": sketch})
        if sketch is not None and getattr(sketch, "Document", None) is not None:
            self.doc = sketch.Document

    def collectors(self):
        return []                # the section is the context sketch, not a graphics pick

    def build_form(self, dlg):
        section = dlg.add_section("Section")
        self.section_block = SelectionBlock("section", "Specify Section", minimum=1)
        self.section_block.setToolTip(
            "The closed profile in the section sketch; an open profile extended to the "
            "surrounding faces is not offered (see Not offered)")
        section.add_widget(self.section_block)

        section = dlg.add_section("Dimensions")
        self.thickness = LengthField("nxRibThickness", minimum=0.0)
        section.add_row("Thickness", self.thickness)
        self.draft = AngleField("nxRibDraft", minimum=-45.0, maximum=45.0)
        section.add_row("Draft Angle", self.draft)

        section = dlg.add_section("Direction")
        self.direction_note = QtWidgets.QLabel(
            "Symmetric about the sketch plane", section)
        self.direction_note.setObjectName("nxRibDirection")
        self.direction_note.setWordWrap(True)
        section.add_widget(self.direction_note)

        section = dlg.add_section("Boolean")
        self.boolean_note = QtWidgets.QLabel(
            "Unite (a Pad in the sketch's Body; no other Boolean is offered)", section)
        self.boolean_note.setObjectName("nxRibBoolean")
        self.boolean_note.setWordWrap(True)
        section.add_widget(self.boolean_note)

        self.thickness.changed.connect(self._changed)
        self.draft.valueChanged.connect(lambda _v: self._changed())

    # ------------------------------------------------------------ values
    def load(self, params):
        self.thickness.set_value_mm(params["thickness"])
        self.draft.setValue(params["draft_angle"])
        self._refresh_section()

    def values(self):
        return {"thickness": self.thickness.value_mm(),
                "draft_angle": float(self.draft.value())}

    def _refresh_section(self):
        problem = profile_problem(self.sketch)
        label = getattr(self.sketch, "Label", getattr(self.sketch, "Name", "sketch"))
        self.section_block.set_items([label] if self.sketch is not None else [], problem)

    def _changed(self):
        self._refresh_section()
        super()._changed()

    # ------------------------------------------------------------ host mapping
    def setup_feature(self, feature, picks, params):
        feature.Profile = self.sketch

    def apply_params(self, feature, params, picks):
        return core.apply_to_feature(feature, params)

    def extra_problems(self, params, picks):
        problems = []
        problem = profile_problem(self.sketch)
        if problem:
            problems.append(problem)
        if self.sketch is not None and body_of(self.sketch) is None:
            problems.append("the rib sketch is not in a Body")
        return problems

    def params_from_feature(self, feature):
        return core.params_from_feature(feature)

    def apply(self):
        """NX's Apply: commit this rib and stay, warning the section is the same sketch."""
        if not super().apply():
            return False
        if self.error is None:
            self.dialog.set_status(
                "warning", "Applied. The section is the same sketch: change the parameters "
                           "for another rib there, or Cancel -- OK would add a second rib "
                           "on the same section")
        return True


def start(sketch=None, feature=None):
    """Open the Rib dialog on a section sketch, or on an existing Rib (Edit Parameters)."""
    if sketch is None and feature is None:
        return None
    return start_panel(RibPanel(sketch=sketch, feature=feature))


def _from_selection():
    """Rib from a preselected sketch; the sketch-first flow in commands is preferred."""
    for pick in selection_picks():
        if pick.kind == "sketch":
            return RibPanel(sketch=pick.leaf)
    return None


COMMANDS = {
    "NXStyle_Rib": FeatureCommand(
        "Rib", "Rib: thicken a closed section sketch symmetrically, with draft",
        "PartDesign_Pad", _from_selection),
}
