# SPDX-License-Identifier: LGPL-2.1-or-later
"""Command controller: one lifecycle for NX commands, however they are started.

    select -> parameterize -> preview -> validate -> commit / cancel -> edit

The ribbon, the shortcut, the Command Finder, the radial menu and the Part Navigator's MB3 menu all run a
command by its name; the command hands over to this controller. The controller owns:

- the document and the target body the command works on;
- the selection scope: the selection when the command started (put back on Cancel), and the Type Filter,
  whose gate is lifted while the command picks its own inputs and restored afterwards;
- one undo transaction per command, opened before the first object is made and closed by the panel's OK
  (commit) or Cancel (abort), so Cancel leaves no preview objects and OK leaves one undo step;
- validation and error state: what cannot be built is shown in the panel and OK is unavailable until it can;
- typed lengths read back from the backend's fields (a misread decimal separator is reported).

The geometry is made by a backend adapter. Extrude is FreeCAD's PartDesign Pad and Pocket (a Part::Extrusion
with Solid off for Body type Sheet), Revolve its Revolution and Groove; Intersect is an additive tool feature
in its own Body wrapped into the target Body by a PartDesign Boolean (Common), as the primitives do. Their own
parameter panel stays open below the NX command box, which holds the section, the target Body and the Boolean
(None, Unite, Subtract, Intersect); for Extrude also the Body type, the Start and End limits and the Draft
angle, and for Revolve the axis (Specify Vector, Specify Point) and the Start and End angle. The box's values
are driven into FreeCAD's panel fields where those are known, because the panel's OK writes its own fields.

The section is NX's Section collector: a whole sketch, or curves of one sketch picked with the Selection bar's
Curve Rule (Single, Tangent or Connected Curves; Inferred Curves takes the whole sketch). Curves can be picked
before the command or while it runs; the feature's Profile is those curves only.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import command_core as core
from . import selection_core
from . import selection_filter
from .qt import QtCore, QtWidgets, Qt, dialog_button, esc_cancels


def _alive(w):
    """False once Qt has deleted the widget behind a Python wrapper."""
    if w is None:
        return False
    try:
        try:
            import shiboken6 as shiboken
        except ImportError:
            import shiboken2 as shiboken
        return shiboken.isValid(w)
    except Exception:
        try:
            w.objectName()
            return True
        except RuntimeError:
            return False


def body_of(obj):
    try:
        g = obj.getParentGeoFeatureGroup()
    except Exception:
        return None
    return g if g is not None and g.isDerivedFrom("PartDesign::Body") else None


def solid_tip(body):
    """The body's tip when it holds a solid, else None."""
    tip = getattr(body, "Tip", None) if body is not None else None
    try:
        if tip is not None and tip.isDerivedFrom("PartDesign::Feature") and tip.Shape.Solids:
            return tip
    except Exception:
        pass
    return None


def _solids(obj):
    try:
        return obj.Shape.Solids if obj is not None and not obj.Shape.isNull() else []
    except Exception:
        return []


def _volume(obj):
    return sum(s.Volume for s in _solids(obj))


def _common_of(body):
    """The PartDesign Boolean (Common) that consumes body as its tool, else None (the primitives' pattern)."""
    if body is None:
        return None
    return next((o for o in getattr(body, "InList", [])
                 if o.TypeId == "PartDesign::Boolean" and getattr(o, "Type", "") == "Common"), None)


def _candidates(doc, sketch_body=None):
    """Bodies the Boolean can target: those with a solid, plus the sketch's Body (shown even while empty).
    [(name, label, has_solid)] in document order."""
    out = []
    for o in doc.Objects:
        if not o.isDerivedFrom("PartDesign::Body"):
            continue
        has_solid = solid_tip(o) is not None
        if has_solid or o is sketch_body:
            out.append((o.Name, o.Label, has_solid))
    return out


def _update_commands():
    try:
        Gui.updateCommands()
    except Exception:
        pass


def _status(text, ms=6000):
    try:
        Gui.getMainWindow().statusBar().showMessage(text, ms)
    except Exception:
        pass
    App.Console.PrintMessage(text + "\n")


def _tasks_dock():
    return Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")


def _plane_pick_open(s=None):
    """FreeCAD asks for the plane of the command's new sketch (PartDesign_NewSketch with nothing selected).

    FreeCAD 1.1 lists the planes first (its 'select feature' panel) and makes the sketch once one is picked.
    FreeCAD 26.3 makes the sketch first and opens its Attachment panel (SketchWorkflow.cpp: the plane list is
    gone, 1.1's preference NewSketchUseAttachmentDialog became the only way; issue #53). That panel is the plane
    pick then: the session's sketch exists, is not in edit, and a task panel is open."""
    dock = _tasks_dock()
    w = dock.findChild(QtWidgets.QWidget, "PartDesignGui__TaskFeaturePick") if dock is not None else None
    if w is not None and w.isVisible():
        return True
    return _attachment_asked(s)


def _new_sketches(doc, before):
    return [o for o in doc.Objects if o.Name not in before and o.isDerivedFrom("Sketcher::SketchObject")]


def _attachment_asked(s):
    """FreeCAD's Attachment panel is open for the sketch it made first for session s (FreeCAD 26.3's plane pick)."""
    if s is None or not s.attaching or s.doc is None:
        return False
    try:
        sketch = s.doc.getObject(s.attaching)
        return sketch is not None and bool(Gui.Control.activeDialog()) and not _sketch_in_edit()
    except Exception:
        return False


def _sketch_in_edit():
    try:
        vp = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument else None
        return vp is not None and vp.Object.isDerivedFrom("Sketcher::SketchObject")
    except Exception:
        return False


# --------------------------------------------------------------------------
# Sections: a whole sketch, or curves of one sketch
# --------------------------------------------------------------------------
class Section:
    """What the Section collector holds: a sketch and its picked curves (edges None: the whole sketch)."""

    def __init__(self, sketch, edges=None, refused=()):
        self.sketch, self.edges, self.refused = sketch, edges, list(refused)


def sketch_pick(doc, obj, sub):
    """(sketch, element) for a pick of a sketch or one of its curves, else None; element '' is the whole sketch.
    Outside sketch edit a curve's 'EdgeN' follows the sketch shape's edge order, as the Profile's names do."""
    try:
        pick = selection_filter.Resolved(doc, obj, sub)
    except Exception:
        return None
    leaf = pick.leaf
    if leaf is None or not leaf.isDerivedFrom("Sketcher::SketchObject"):
        return None
    if pick.element and not pick.element.startswith("Edge"):
        return None                                  # a point of the sketch
    return leaf, pick.element


def edge_records(sketch):
    from .collector_ui import edge_records as records
    try:
        return records(sketch.Shape)
    except Exception:
        return {}


def expand(sketch, element, rule):
    """The curves one pick adds to a section under the curve rule; None for the whole sketch."""
    if not element or rule == "inferred":
        return None
    if rule == "single":
        return [element]
    return selection_core.chain(edge_records(sketch), element, rule) or [element]


def section_of_selection(rule=None):
    """The Section the selection gives, or None when it holds no sketch and no sketch curve (a face or a plane:
    the command sketches on it). Picks of a second sketch are refused (FreeCAD's Profile is one object)."""
    rule = rule or selection_filter.manager().curve_rule
    picks = []
    for s in Gui.Selection.getSelectionEx("", 0):
        for sub in (s.SubElementNames or ("",)):
            sp = sketch_pick(s.DocumentName, s.ObjectName, sub)
            if sp is not None:
                picks.append(sp)
    if not picks:
        return None
    objs = {sk.Name: sk for sk, _ in picks}
    named = []
    for sk, el in picks:
        curves = expand(sk, el, rule)
        named += [(sk.Name, "")] if curves is None else [(sk.Name, e) for e in curves]
    name, edges, refused = core.section_from_picks(named)
    return Section(objs[name], edges, sorted({objs[n].Label for n, _ in refused}))


def _origin_axis(body, axis):
    for o in body.Origin.OriginFeatures:
        if getattr(o, "Role", "") == f"{axis}_Axis" or o.Name.startswith(f"{axis}_Axis"):
            return o
    raise core.CommandError(f"{body.Label} has no {axis} axis")


def _sketch_line(sketch, sub):
    """(point, direction) of a sketch axis or line, in global coordinates."""
    pl = sketch.getGlobalPlacement()
    if sub in ("H_Axis", "V_Axis"):
        local = App.Vector(1, 0, 0) if sub == "H_Axis" else App.Vector(0, 1, 0)
        return pl.Base, pl.Rotation.multVec(local)
    e = sketch.Shape.getElement(sub)                 # the shape is placed already
    a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
    d = b - a
    d.normalize()
    return a, d


def is_line(sketch, sub):
    try:
        return sketch.Shape.getElement(sub).Curve.TypeId == "Part::GeomLine"
    except Exception:
        return False


# --------------------------------------------------------------------------
# Adapters: Extrude (Pad, Pocket) and Revolve (Revolution, Groove)
def _writable(feature, prop):
    """Midplane is deprecated where a feature has SideType, and writing it there, even False, puts the
    feature back to one side (measured in FreeCAD 1.1.4)."""
    return prop in feature.PropertiesList and not (prop == "Midplane" and "SideType" in feature.PropertiesList)


def _cuts(type_id):
    """A Pocket or Groove: its default direction is against the section's normal."""
    return type_id.split("::")[-1] in ("Pocket", "Groove")


# --------------------------------------------------------------------------
class SectionAdapter:
    """What Extrude and Revolve share: a section, the Boolean, a feature in the sketch's Body or a new one."""
    name = ""
    TYPES = ()
    CARRY = ()                       # kept when the Boolean changes the backend
    LENGTH_FIELDS = ()               # backend fields whose typed text is read back
    KEY_PROPS = ()                   # properties whose change is validated again
    NOUN = ""
    OPTIONS = core.EXTRUDE_OPTIONS
    NOTE = core.SHORT_NOTE
    TIP_NOTE = core.DIRECTION_NOTE

    def accepts(self, obj):
        return obj is not None and obj.TypeId in self.TYPES and body_of(obj) is not None

    @staticmethod
    def preselected_section():
        return section_of_selection()

    def mode_of(self, feature):
        return core.mode_of(feature.TypeId, getattr(feature, "BaseFeature", None) is not None,
                            common=_common_of(body_of(feature)) is not None)

    def carry(self, feature):
        out = {}
        for p in self.CARRY:
            if p in feature.PropertiesList:
                v = getattr(feature, p)
                out[p] = getattr(v, "Value", v)
        return out

    def plan(self, mode, has_body, has_solid, label, target=None, target_solid=None, target_label=None,
             body_type="solid"):
        raise NotImplementedError

    def setup(self, s, feature, body, profile):
        """Adapter properties before the first recompute."""

    def read(self, s, feature):
        """Session state from an existing feature (Edit Parameters)."""

    def rows(self, box, form, s):
        """The adapter's own rows in the command box."""

    def refresh(self, box, s):
        pass

    def problem(self, s):
        """An adapter input that cannot be built (shown as the error), or None."""
        return None

    def sync(self, s, feature):
        """The box's state from what FreeCAD's panel changed."""

    @staticmethod
    def binder_support(s):
        body, sk = s.sketch_body, s.sketch
        if s.edges is None:
            # the sketch through its own Body, as FreeCAD's binder command links it: placement stays global
            return [(body, (sk.Name + ".",))] if body is not None else [(sk, ("",))]
        return [(body, tuple(f"{sk.Name}.{e}" for e in s.edges))] if body is not None else [(sk, tuple(s.edges))]

    def build(self, s, plan):
        """Make the feature for plan inside the open transaction; returns (feature, result): the feature
        FreeCAD's panel edits, and the feature that holds the result (the Boolean (Common) wrapper for
        Intersect, else the feature itself)."""
        doc = s.doc
        if plan.get("body_type") == "sheet":
            feature = self._build_sheet(s, plan)
            return feature, feature
        if plan["body"] == "new":
            body = doc.addObject("PartDesign::Body", "Body")
        elif plan["body"] == "target":
            body = doc.getObject(plan["target"])
        else:
            body = s.sketch_body
        if plan["binder"] or body is not s.sketch_body:
            profile = body.newObject("PartDesign::SubShapeBinder", "Section")
            profile.Support = self.binder_support(s)
        else:
            profile = s.sketch
        target = s.sketch_body if plan["target"] == "sketch" else \
            doc.getObject(plan["target"]) if plan["target"] else body
        prev = solid_tip(target) if plan["target"] else solid_tip(body)
        feature = body.newObject(plan["feature"], plan["feature"].split("::")[-1])
        feature.Profile = (profile, list(s.edges) if profile is s.sketch and s.edges else [""])
        self.setup(s, feature, body, profile)
        for k, v in s.carried.items():
            if not _writable(feature, k):
                continue
            if k in ("Type", "SideType") and v not in (feature.getEnumerationsOfProperty(k) or ()):
                continue
            try:
                setattr(feature, k, v)
            except Exception:
                pass
        result = feature
        if plan["common"]:
            # Intersect: the tool Body is combined into the target, as the primitives build it
            wrapper = target.newObject("PartDesign::Boolean", "Intersect")
            wrapper.Type = "Common"
            wrapper.addObject(body)
            result = wrapper
            if getattr(body, "ViewObject", None) is not None:
                body.ViewObject.Visibility = False
        # a whole sketch goes out of sight, as FreeCAD's commands do; a sketch used in part stays shown (NX keeps
        # it, and its other curves are still to be picked)
        hide = [profile] if profile is not s.sketch else []
        if s.edges is None:
            hide.append(s.sketch)
        for o in hide:
            if getattr(o, "ViewObject", None) is not None:
                o.ViewObject.Visibility = False
        if prev is not None and getattr(prev, "ViewObject", None) is not None:
            for prop in ("ShapeAppearance", "LineColor", "PointColor", "Transparency", "DisplayMode"):
                try:
                    setattr(result.ViewObject, prop, getattr(prev.ViewObject, prop))
                except Exception:
                    pass
            prev.ViewObject.Visibility = False
        doc.recompute()
        return feature, result

    def _build_sheet(self, s, plan):
        """Body type Sheet: a Part::Extrusion with Solid off, of the whole sketch (its Base is one object)."""
        if s.edges:
            raise core.CommandError(core.SHEET_CURVES)
        doc = s.doc
        feature = doc.addObject("Part::Extrusion", "Extrusion")
        feature.Base = s.sketch
        feature.Solid = False
        feature.DirMode = "Custom"
        feature.Dir = s.sketch.getGlobalPlacement().Rotation.multVec(App.Vector(0, 0, 1))
        self.sheet_limits(feature, core.extrude_limits(*s.extrude_limits))
        self.sheet_draft(feature, s.draft)
        if getattr(s.sketch, "ViewObject", None) is not None:
            s.sketch.ViewObject.Visibility = False
        doc.recompute()
        return feature

    @staticmethod
    def sheet_limits(feature, lim):
        for k, v in core.extrusion_limit_props(lim).items():
            setattr(feature, k, v)

    @staticmethod
    def sheet_draft(feature, draft):
        for k, v in core.extrusion_draft_props(draft, feature.Symmetric).items():
            setattr(feature, k, v)

    def apply_section(self, s, feature):
        """The section changed while the panel is open: the Profile (or the new Body's binder) follows."""
        if feature.TypeId == "Part::Extrusion":
            if not s.edges:           # picked curves are refused (problem); the sheet stays on the whole sketch
                feature.Base = s.sketch
                s.doc.recompute()
            return
        prof = feature.Profile[0] if feature.Profile else None
        if prof is not None and prof.TypeId == "PartDesign::SubShapeBinder":
            prof.Support = self.binder_support(s)
        else:
            feature.Profile = (s.sketch, list(s.edges) if s.edges else [""])
        s.doc.recompute()


class ExtrudeAdapter(SectionAdapter):
    """NX Extrude on PartDesign Pad (None, Unite, Intersect's tool) and Pocket (Subtract), and on a
    Part::Extrusion with Solid off for Body type Sheet. The box's Start, End and Draft drive FreeCAD's panel
    fields (lengthEdit, lengthEdit2, taperEdit, checkBoxReversed, the sidesmode list -- the names the
    tutorial replay types into), whose OK writes its own values; a property set behind the panel would be
    overwritten. For a Sheet the panel is Part's, whose fields are not known here, so the properties are set
    and the overwrite risk is stated in the panel instead."""
    name = "Extrude"
    TYPES = ("PartDesign::Pad", "PartDesign::Pocket")
    CARRY = ("Type", "SideType", "Length", "Length2", "Midplane", "Reversed", "TaperAngle", "TaperAngle2")
    LENGTH_FIELDS = ("length", "offset")
    KEY_PROPS = ("Type", "SideType", "Length", "Length2", "Midplane", "Reversed", "UpToFace", "TaperAngle",
                 "TaperAngle2", "Solid", "LengthFwd", "LengthRev", "Symmetric", "TaperAngleRev")
    NOUN = "extrusion"

    def accepts(self, obj):
        if super().accepts(obj):
            return True
        return obj is not None and obj.TypeId == "Part::Extrusion" and not getattr(obj, "Solid", True)

    def plan(self, mode, has_body, has_solid, label, target=None, target_solid=None, target_label=None,
             body_type="solid"):
        return core.plan_extrude(mode, has_body, has_solid, label, target=target,
                                 target_solid=target_solid, target_label=target_label, body_type=body_type)

    def setup(self, s, feature, body, profile):
        if profile is not s.sketch:
            # a binder's face may point either way (measured: opposite to the sketch normal on XZ); NX
            # extrudes along the section's normal, so say so as the Pad's custom direction
            normal = s.sketch.getGlobalPlacement().Rotation.multVec(App.Vector(0, 0, -1 if _cuts(feature.TypeId) else 1))
            feature.UseCustomVector = True
            feature.Direction = body.getGlobalPlacement().Rotation.inverted().multVec(normal)
        if s.extrude_set:
            self._apply_limits(feature, core.extrude_limits(*s.extrude_limits))
        if s.draft_set:
            self._apply_draft(feature, s.draft)

    @staticmethod
    def _apply_limits(feature, lim):
        for k in ("Type", "SideType"):
            if k in feature.PropertiesList and lim[k] in (feature.getEnumerationsOfProperty(k) or ()):
                try:
                    setattr(feature, k, lim[k])
                except Exception:
                    pass
        for k in ("Length", "Length2", "Midplane", "Reversed"):
            if _writable(feature, k):
                try:
                    setattr(feature, k, lim[k])
                except Exception:
                    pass

    @staticmethod
    def _apply_draft(feature, draft):
        for k, v in (("TaperAngle", draft[0]), ("TaperAngle2", draft[1])):
            if k in feature.PropertiesList and v is not None:
                try:
                    setattr(feature, k, v)
                except Exception:
                    pass

    @staticmethod
    def _limits_of(feature):
        if feature.TypeId == "Part::Extrusion":
            return core.extrusion_limits_of(feature.LengthFwd.Value, feature.LengthRev.Value,
                                            bool(feature.Symmetric), bool(feature.Reversed))
        props = feature.PropertiesList
        length = feature.Length.Value if "Length" in props else 0.0
        length2 = feature.Length2.Value if "Length2" in props else 0.0
        side = getattr(feature, "SideType", None)
        return core.extrude_limits_of(getattr(feature, "Type", "Length"), length, length2,
                                      bool(getattr(feature, "Midplane", False)),
                                      bool(getattr(feature, "Reversed", False)), side)

    def read(self, s, feature):
        s.body_type = "sheet" if feature.TypeId == "Part::Extrusion" else "solid"
        s.draft = tuple(getattr(feature, k).Value if k in feature.PropertiesList else 0.0
                        for k in self._draft_names(feature))
        s.extrude_limits = self._limits_of(feature) or s.extrude_limits

    @staticmethod
    def _draft_names(feature):
        return ("TaperAngle", "TaperAngleRev" if feature.TypeId == "Part::Extrusion" else "TaperAngle2")

    def sync(self, s, feature):
        """FreeCAD's panel may have changed the limits or the draft: the box follows (typed values that are
        not a valid pair yet stay as typed, as Revolve's do)."""
        if not s.limit_error:
            s.extrude_limits = self._limits_of(feature) or s.extrude_limits
        if not s.draft_error:
            s.draft = tuple(getattr(feature, k).Value if k in feature.PropertiesList else s.draft[i]
                            for i, k in enumerate(self._draft_names(feature)))

    def problem(self, s):
        if s.body_type == "sheet" and s.edges:
            return core.SHEET_CURVES
        return s.limit_error or s.draft_error

    # ------------------------------------------------------------ the box
    def rows(self, box, form, s):
        box.body_type = QtWidgets.QComboBox(box)
        box.body_type.setObjectName("nxBodyType")
        box.body_type.setToolTip("Body Type: Solid, or Sheet (Boolean None only, a surface body)")
        for key, label in core.BODY_TYPES:
            box.body_type.addItem(label, key)
        form.addRow("Body Type", box.body_type)
        box.start, box.end = QtWidgets.QDoubleSpinBox(box), QtWidgets.QDoubleSpinBox(box)
        for sb, name, tip in ((box.start, "nxExtrudeStart", "Start limit"), (box.end, "nxExtrudeEnd", "End limit")):
            sb.setObjectName(name)
            sb.setRange(-1e7, 1e7)
            sb.setDecimals(6)
            sb.setSuffix(" mm")
            sb.setKeyboardTracking(False)
            sb.setToolTip(f"{tip}, mm from the sketch plane along the extrusion direction; one limit must "
                          "be 0 or the two on opposite sides (a start offset is not offered)")
        lrow = QtWidgets.QHBoxLayout()
        lrow.addWidget(QtWidgets.QLabel("Start", box))
        lrow.addWidget(box.start, 1)
        lrow.addWidget(QtWidgets.QLabel("End", box))
        lrow.addWidget(box.end, 1)
        form.addRow("Limits", lrow)
        box.draft, box.draft2 = QtWidgets.QDoubleSpinBox(box), QtWidgets.QDoubleSpinBox(box)
        for sb, name, tip in ((box.draft, "nxDraftAngle", "Draft angle"),
                              (box.draft2, "nxDraftAngle2", "2nd draft angle (two-sided)")):
            sb.setObjectName(name)
            sb.setRange(-core.DRAFT_MAX, core.DRAFT_MAX)
            sb.setDecimals(6)
            sb.setSuffix(" °")
            sb.setKeyboardTracking(False)
            sb.setToolTip(f"{tip}: the taper of the walls from the sketch plane, degrees; draft from the "
                          "section, asymmetric and matched ends are not offered")
        drow = QtWidgets.QHBoxLayout()
        drow.addWidget(box.draft, 1)
        drow.addWidget(box.draft2, 1)
        form.addRow("Draft", drow)
        ctl = box.ctl
        box.body_type.activated.connect(lambda i: ctl.change_body_type(box.body_type.itemData(i)))
        box.start.editingFinished.connect(lambda: ctl.change_extrude_limits(box.start.value(), box.end.value()))
        box.end.editingFinished.connect(lambda: ctl.change_extrude_limits(box.start.value(), box.end.value()))
        box.draft.editingFinished.connect(lambda: ctl.change_draft(box.draft.value(), box.draft2.value()))
        box.draft2.editingFinished.connect(lambda: ctl.change_draft(box.draft.value(), box.draft2.value()))
        if s.edit:
            box.body_type.setEnabled(False)
            box.body_type.setToolTip("Changing the Body type of an existing Extrude is not offered: delete "
                                     "it and extrude again")

    def refresh(self, box, s):
        start, end = s.extrude_typed or s.extrude_limits
        f = s.feature()
        two_sided = f is not None and self._draft_names(f)[1] in f.PropertiesList \
            and not (f.TypeId == "Part::Extrusion" and f.Symmetric)
        box.draft2.setEnabled(two_sided)
        box.draft2.setToolTip("2nd draft angle (two-sided)" if two_sided else
                              "No 2nd taper angle on this feature: one draft angle for both sides")
        for w, value in ((box.body_type, None), (box.start, start), (box.end, end),
                         (box.draft, s.draft[0]), (box.draft2, s.draft[1])):
            w.blockSignals(True)
            if value is None:
                i = w.findData(s.body_type)
                if i >= 0:
                    w.setCurrentIndex(i)
            elif not w.hasFocus():
                w.setValue(value)
            w.blockSignals(False)

    # ------------------------------------------------------------ FreeCAD's panel
    @staticmethod
    def _panel_widgets():
        """FreeCAD's Pad/Pocket panel fields, by the object names the tutorial replay types into; the Type
        list has no known name, so it is found by its entries (Dimension / Two dimensions)."""
        a = _tasks_dock()
        if a is None:
            return None
        found = {"length": a.findChild(QtWidgets.QAbstractSpinBox, "lengthEdit"),
                 "length2": a.findChild(QtWidgets.QAbstractSpinBox, "lengthEdit2"),
                 "taper": a.findChild(QtWidgets.QAbstractSpinBox, "taperEdit")
                 or a.findChild(QtWidgets.QAbstractSpinBox, "taper"),
                 "taper2": a.findChild(QtWidgets.QAbstractSpinBox, "taperEdit2")
                 or a.findChild(QtWidgets.QAbstractSpinBox, "taper2"),
                 "reversed": a.findChild(QtWidgets.QCheckBox, "checkBoxReversed"),
                 "sides": a.findChild(QtWidgets.QComboBox, "sidesmode"),
                 "type": None}
        for combo in a.findChildren(QtWidgets.QComboBox):
            if combo.objectName().startswith("nx") or combo is found["sides"]:
                continue
            texts = [combo.itemText(i).lower() for i in range(combo.count())]
            if any("two dimension" in t for t in texts) and any(t.strip() == "dimension" for t in texts):
                found["type"] = combo
                break
        return found

    @staticmethod
    def _set_combo(combo, text_part):
        for i in range(combo.count()):
            if text_part.lower() in combo.itemText(i).lower():
                if combo.currentIndex() != i:
                    combo.setCurrentIndex(i)
                    try:
                        combo.activated.emit(i)          # FreeCAD 1.1 dialogs react to 'activated'
                    except Exception:
                        combo.activated[int].emit(i)
                return True
        return False

    @staticmethod
    def _show(field, value, unit):
        from . import precise_input
        from .quantity_core import decimals_needed
        q = App.Units.Quantity(f"{value!r} {unit}")
        precise_input.show_with(field, q, max(decimals_needed(value), precise_input.preference_decimals()))

    def drive_limits(self, s, feature, lim):
        """Start/End into FreeCAD's panel, as typed there; False when its fields are not found (the caller
        then says so instead of setting properties the panel's OK would overwrite)."""
        w = self._panel_widgets()
        if w is None or w["length"] is None or w["reversed"] is None:
            return False
        if w["type"] is not None:
            self._set_combo(w["type"], "two dimensions" if lim["Type"] == "TwoLengths" else "dimension")
        if w["sides"] is not None:
            self._set_combo(w["sides"], {"One side": "one side", "Two sides": "two side",
                                         "Symmetric": "symmetric"}[lim["SideType"]])
        self._show(w["length"], lim["Length"], "mm")
        if w["length2"] is not None:
            self._show(w["length2"], lim["Length2"], "mm")
        if w["reversed"].isChecked() != lim["Reversed"]:
            w["reversed"].setChecked(lim["Reversed"])
        return True

    def drive_draft(self, s, feature, draft):
        """Draft angle(s) into FreeCAD's panel; False when its taper field is not found. A 2nd angle with
        no field of its own is set on the property and named in the returned note."""
        w = self._panel_widgets()
        if w is None or w["taper"] is None:
            return False, ""
        self._show(w["taper"], draft[0], "deg")
        note = ""
        if "TaperAngle2" in feature.PropertiesList and draft[1] is not None:
            if w["taper2"] is not None:
                self._show(w["taper2"], draft[1], "deg")
            else:
                feature.TaperAngle2 = draft[1]
                note = ("the 2nd draft angle has no field in FreeCAD's panel: it is set on the feature and "
                        "its OK may overwrite it")
        return True, note


class RevolveAdapter(SectionAdapter):
    """NX Revolve on PartDesign Revolution (None, Unite) and Groove (Subtract). The NX box's Axis and Limits drive
    FreeCAD's panel, whose own values are what its OK writes (measured: a property set while the panel is open is
    overwritten on OK). An axis FreeCAD's axis list does not hold is set before the panel opens: the command is
    rebuilt for it, as for a change of Boolean."""
    name = "Revolve"
    TYPES = ("PartDesign::Revolution", "PartDesign::Groove")
    CARRY = ("Midplane",)
    KEY_PROPS = ("Type", "Angle", "Angle2", "Midplane", "Reversed", "ReferenceAxis", "UpToFace")
    NOUN = "revolved section"
    OPTIONS = core.REVOLVE_OPTIONS
    NOTE = core.REVOLVE_NOTE
    TIP_NOTE = ""

    def plan(self, mode, has_body, has_solid, label, target=None, target_solid=None, target_label=None,
             body_type="solid"):
        return core.plan_revolve(mode, has_body, has_solid, label, target=target,
                                 target_solid=target_solid, target_label=target_label, body_type=body_type)

    # ------------------------------------------------------------ axis
    def reference(self, s, body, ref):
        """The ReferenceAxis link for an axis of core.revolve_axis in the feature's Body."""
        if ref["kind"] == "origin":
            return (_origin_axis(body, ref["axis"]), [""])
        if ref["kind"] == "sketch" and body is s.sketch_body:
            return (s.sketch, [ref["sub"]])
        if ref["kind"] == "sketch":
            # a new Body cannot link the other Body's sketch: the same line as a datum line of its own
            point, direction = _sketch_line(s.sketch, ref["sub"])
        else:
            point, direction = App.Vector(*ref["point"]), App.Vector(*ref["direction"])
        line = body.newObject("PartDesign::Line", "RevolveAxis")
        line.MapMode = "Deactivated"
        line.Placement = body.getGlobalPlacement().inverse().multiply(
            App.Placement(point, App.Rotation(App.Vector(0, 0, 1), direction)))
        return (line, [""])

    def carry(self, feature):
        out = super().carry(feature)
        if self.axis_of(None, feature)[0] is None and getattr(feature, "ReferenceAxis", None):
            out["ReferenceAxis"] = feature.ReferenceAxis    # one from FreeCAD's list the box has no entry for
            out["Reversed"] = feature.Reversed
        return out

    def setup(self, s, feature, body, profile):
        lim = core.revolve_limits(*s.limits)
        feature.Type = lim["Type"]
        feature.Angle = lim["Angle"]
        if "Angle2" in feature.PropertiesList:
            feature.Angle2 = lim["Angle2"]
        if s.axis["vector"] == "other":
            return                                       # carried as it was
        ref = core.revolve_axis(s.axis["vector"], s.axis["point"])
        feature.ReferenceAxis = self.reference(s, body, ref)
        feature.Reversed = ref["reversed"] != lim["flip"]

    def axis_reversed(self, s):
        try:
            return core.revolve_axis(s.axis["vector"], s.axis["point"])["reversed"]
        except core.CommandError:
            return False

    def axis_of(self, s, feature):
        """The Specify Vector entry and point the feature's ReferenceAxis stands for."""
        ref = getattr(feature, "ReferenceAxis", None)
        if not ref or ref[0] is None:
            return None, (0.0, 0.0, 0.0)
        obj, subs = ref[0], ref[1]
        sub = subs[0] if subs else ""
        body = body_of(feature)
        if body is not None and obj in body.Origin.OriginFeatures:
            return core.vector_of("origin", getattr(obj, "Role", obj.Name), False), (0.0, 0.0, 0.0)
        if obj.isDerivedFrom("Sketcher::SketchObject"):
            return core.vector_of("sketch", sub, False), (0.0, 0.0, 0.0)
        if obj.isDerivedFrom("PartDesign::Line"):
            pl = obj.getGlobalPlacement()
            d = pl.Rotation.multVec(App.Vector(0, 0, 1))
            p = pl.Base
            for key, _l, axis, rev in core.VECTORS:
                v = core.AXIS_DIRS[axis]
                if (App.Vector(*v) * (-1 if rev else 1) - d).Length < 1e-9:
                    return key, (p.x, p.y, p.z)
        return None, (0.0, 0.0, 0.0)

    @staticmethod
    def _limits(feature, flip):
        angle2 = feature.Angle2.Value if "Angle2" in feature.PropertiesList else 0.0
        return core.limits_of(feature.Type, feature.Angle.Value, angle2, flip, feature.Midplane)

    def read(self, s, feature):
        vector, point = self.axis_of(s, feature)
        s.axis = {"vector": vector or "other", "point": point}
        s.limits = self._limits(feature, feature.Reversed) or s.limits

    @staticmethod
    def _same_axis(a, b):
        try:
            ra, rb = core.revolve_axis(a["vector"], a["point"]), core.revolve_axis(b["vector"], b["point"])
        except core.CommandError:
            return False
        key = ("kind", "axis", "sub")
        if any(ra.get(k) != rb.get(k) for k in key):
            return False
        return all(abs(x - y) < 1e-6 for x, y in zip(ra.get("point", ()), rb.get("point", ())))

    def sync(self, s, feature):
        """FreeCAD's panel may have changed the axis or the angles: the box follows. A reversed vector and a
        reversed sweep are one Reversed property: the box keeps its vector while the axis is the one it set."""
        vector, point = self.axis_of(s, feature)
        if not (vector and self._same_axis(s.axis, {"vector": vector, "point": point})):
            s.axis = {"vector": vector or "other", "point": point}
        lim = self._limits(feature, feature.Reversed != self.axis_reversed(s))
        if lim is not None and not s.limit_error:
            s.limits = lim

    # ------------------------------------------------------------ the box
    def rows(self, box, form, s):
        box.vector = QtWidgets.QComboBox(box)
        box.vector.setObjectName("nxSpecifyVector")
        box.vector.setToolTip("Specify Vector: the direction of the axis; with Specify Point it is the axis")
        for key, label, _a, _r in core.VECTORS:
            box.vector.addItem(label, key)
        for key, label, _sub in core.SKETCH_AXES:
            box.vector.addItem(label, key)
        box.pick_line = QtWidgets.QToolButton(box)
        box.pick_line.setObjectName("nxPickAxisLine")
        box.pick_line.setText("Line…")
        box.pick_line.setCheckable(True)
        box.pick_line.setToolTip("Pick a line of the sketch as the axis")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(box.vector, 1)
        row.addWidget(box.pick_line)
        form.addRow("Specify Vector", row)
        box.point = []
        prow = QtWidgets.QHBoxLayout()
        for c in "XYZ":
            sb = QtWidgets.QDoubleSpinBox(box)
            sb.setObjectName(f"nxPoint{c}")
            sb.setRange(-1e7, 1e7)
            sb.setDecimals(6)
            sb.setSuffix(" mm")
            sb.setKeyboardTracking(False)
            sb.setToolTip(f"Specify Point {c} (absolute, mm): the axis passes through this point")
            box.point.append(sb)
            prow.addWidget(sb)
        form.addRow("Specify Point", prow)
        box.start, box.end = QtWidgets.QDoubleSpinBox(box), QtWidgets.QDoubleSpinBox(box)
        for sb, name, tip in ((box.start, "nxLimitStart", "Start angle"), (box.end, "nxLimitEnd", "End angle")):
            sb.setObjectName(name)
            sb.setRange(-360.0, 360.0)
            sb.setDecimals(6)
            sb.setSuffix(" °")
            sb.setKeyboardTracking(False)
            sb.setToolTip(f"{tip}, degrees about the axis (right hand rule)")
        lrow = QtWidgets.QHBoxLayout()
        lrow.addWidget(QtWidgets.QLabel("Start", box))
        lrow.addWidget(box.start, 1)
        lrow.addWidget(QtWidgets.QLabel("End", box))
        lrow.addWidget(box.end, 1)
        form.addRow("Limits", lrow)
        ctl = box.ctl
        box.vector.activated.connect(lambda i: ctl.change_axis(box.vector.itemData(i), None))
        for sb in box.point:
            sb.editingFinished.connect(lambda: ctl.change_axis(None, tuple(w.value() for w in box.point)))
        box.start.editingFinished.connect(lambda: ctl.change_limits(box.start.value(), box.end.value()))
        box.end.editingFinished.connect(lambda: ctl.change_limits(box.start.value(), box.end.value()))
        box.pick_line.toggled.connect(ctl.pick_axis_line)
        if s.edit:
            for w in [box.vector, box.pick_line] + box.point:
                w.setEnabled(False)
                w.setToolTip("Change the axis of an existing Revolve in FreeCAD's axis list below")

    def refresh(self, box, s):
        vector = s.axis["vector"]
        i = box.vector.findData(vector)
        if i < 0 and vector:
            label = (f"Line {vector[5:]}" if vector.startswith("line:") else "Datum or edge (FreeCAD's axis list)")
            box.vector.addItem(label, vector)
            i = box.vector.findData(vector)
        start, end = s.limits_typed or s.limits
        for w, value in [(box.vector, None)] + list(zip(box.point, s.axis["point"])) + \
                [(box.start, start), (box.end, end)]:
            w.blockSignals(True)
            if value is None:
                w.setCurrentIndex(i)
            elif not w.hasFocus():
                w.setValue(value)
            w.blockSignals(False)
        box.pick_line.blockSignals(True)
        box.pick_line.setChecked(s.axis_pick)
        box.pick_line.blockSignals(False)

    def problem(self, s):
        return s.limit_error or s.axis_error

    # ------------------------------------------------------------ FreeCAD's panel
    @staticmethod
    def _panel_widgets(s):
        a = _tasks_dock()                                # FreeCAD's names; the NX box's own differ
        if a is None:
            return None
        found = {"mode": a.findChild(QtWidgets.QComboBox, "changeMode"),
                 "angle": a.findChild(QtWidgets.QAbstractSpinBox, "revolveAngle"),
                 "angle2": a.findChild(QtWidgets.QAbstractSpinBox, "revolveAngle2"),
                 "reversed": a.findChild(QtWidgets.QCheckBox, "checkBoxReversed")}
        return found if all(found.values()) else None

    def drive(self, s, feature, lim, reversed_):
        """Type, angles and Reversed into FreeCAD's panel, as typed there; False when its fields are not found."""
        w = self._panel_widgets(s)
        if w is None:
            return False
        from . import precise_input
        from .quantity_core import decimals_needed
        types = feature.getEnumerationsOfProperty("Type")
        idx = types.index(lim["Type"])
        if w["mode"].currentIndex() != idx:
            w["mode"].setCurrentIndex(idx)
            try:
                w["mode"].activated.emit(idx)            # FreeCAD 1.1 dialogs react to 'activated'
            except Exception:
                w["mode"].activated[int].emit(idx)
        for field, value in ((w["angle"], lim["Angle"]), (w["angle2"], lim["Angle2"])):
            q = App.Units.Quantity(f"{value!r} deg")
            precise_input.show_with(field, q, max(decimals_needed(value), precise_input.preference_decimals()))
        if w["reversed"].isChecked() != reversed_:
            w["reversed"].setChecked(reversed_)
        return True


ADAPTERS = {"Extrude": ExtrudeAdapter(), "Revolve": RevolveAdapter()}


def adapter_for(obj):
    found = next((a for a in ADAPTERS.values() if a.accepts(obj)), None)
    if found is not None:
        return found
    # the Boolean (Common) wrapper of an Intersect: its tool feature's adapter
    if obj is not None and getattr(obj, "TypeId", None) == "PartDesign::Boolean" \
            and getattr(obj, "Type", "") == "Common" and len(getattr(obj, "Group", [])) == 1:
        tip = getattr(obj.Group[0], "Tip", None)
        return next((a for a in ADAPTERS.values() if a.accepts(tip)), None)
    return None


# --------------------------------------------------------------------------
# Session state and the NX command box
# --------------------------------------------------------------------------
class Session:
    def __init__(self, adapter, requested=None, feature=None):
        self.adapter = adapter
        self.requested = requested
        self.edit = feature is not None
        self.stage = "select"            # select (-> switching) -> build -> parameterize -> committed | cancelled | failed
        self.doc = feature.Document if feature is not None else App.ActiveDocument
        self.sketch = self.sketch_body = self.body = None
        self.edges = None                # the section's curves of the sketch; None: the whole sketch
        self.picks = []                  # picks waiting for the controller: ('add' | 'remove', sketch, element)
        self.picking = False             # the controller is selecting the section itself (not a user's pick)
        self.attaching = None            # the sketch FreeCAD made first and asks the plane of (see _plane_pick_open)
        self.axis = {"vector": "sketch_v", "point": (0.0, 0.0, 0.0)}   # Revolve: FreeCAD's default axis
        self.limits = (0.0, 360.0)
        self.limits_typed = None         # Revolve: Start and End as typed while they are no valid pair (kept, as NX does)
        self.axis_pick = False           # Revolve: the next sketch line picked is the axis
        self.limit_error = self.axis_error = None
        self.target_name = None          # the Boolean's target Body; None: a new body (Boolean None)
        self.candidates = []             # [(name, label, has_solid)] the Body list offers
        self.body_type = "solid"         # Extrude: 'solid' or 'sheet'
        self.extrude_limits = (0.0, 10.0)   # Extrude Start, End (mm); FreeCAD's Pad default length
        self.extrude_typed = None        # Start and End as typed while they are no valid pair
        self.extrude_set = False         # the box's limits were typed (setup applies them on a rebuild)
        self.draft = (0.0, 0.0)          # Extrude Draft angle and 2nd draft angle (degrees)
        self.draft_set = False
        self.draft_error = None
        self.result_name = None          # the result feature (the Boolean wrapper for Intersect)
        self.has_body = self.has_solid = False
        self.feature_name = feature.Name if feature is not None else None
        self.mode = None
        self.carried = {}
        self.base_volume, self.base_solids = 0.0, 0
        self.error = self.notice = None
        self.warnings = []
        self.field_issues = {}
        self.typed = {}
        self.swapping = False
        self.cancelled = False           # Cancel or Esc, which the controller handles itself
        self.result_body = None          # the Body that holds the committed feature
        self.box = self.anchor = None
        self.filtered = []               # the application (Esc), then the panel's Cancel buttons
        self.key = None
        self.undo_names = list(self.doc.UndoNames) if self.doc is not None else []
        self.selection = [(x.DocumentName, x.ObjectName, sub) for x in Gui.Selection.getSelectionEx("", 0)
                          for sub in (x.SubElementNames or ("",))]
        self.active_body = None
        try:
            self.active_body = Gui.ActiveDocument.ActiveView.getActiveObject("pdbody")
        except Exception:
            pass
        self.visibility = {}
        self.gate_kind = None
        self.gate_kinds = ()
        self.transaction = None   # name of the transaction this session opened, if any

    def remember_visibility(self, *objs):
        for o in objs:
            if o is not None and getattr(o, "ViewObject", None) is not None and o.Name not in self.visibility:
                self.visibility[o.Name] = o.ViewObject.Visibility

    def feature(self):
        try:
            return self.doc.getObject(self.feature_name) if self.feature_name else None
        except Exception:
            return None

    def result(self):
        try:
            return self.doc.getObject(self.result_name) if self.result_name else self.feature()
        except Exception:
            return self.feature()

    def section_text(self):
        if self.sketch is None:
            return "-"
        if self.edges is None:
            return self.sketch.Label
        return f"{self.sketch.Label}: {len(self.edges)} curve{'s' if len(self.edges) != 1 else ''}"


STYLE = {"error": "color: #B00020;", "warning": "color: #8A5A00;", "ok": "color: #0B6E79;"}


class SectionLine(QtWidgets.QWidget):
    """NX's Section collector in the command box: '✔ Select Curve (10)' (the curves in its tooltip), the Curve Rule,
    and the latest refused pick."""

    def __init__(self, collector, parent):
        super().__init__(parent)
        self.collector = collector
        self.setObjectName("nxSectionCurves")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel(self)
        self.status.setObjectName("nxSectionCount")
        self.rule = QtWidgets.QComboBox(self)
        self.rule.setObjectName("nxCurveRule")
        self.rule.setToolTip("Curve Rule (as on the Selection bar): what one pick adds to the section")
        for label, key in selection_core.SECTION_RULES:
            self.rule.addItem(label, key)
        row.addWidget(self.status, 1)
        row.addWidget(self.rule)
        lay.addLayout(row)
        self.message = QtWidgets.QLabel(self)
        self.message.setObjectName("nxSectionMessage")
        self.message.setWordWrap(True)
        self.message.setStyleSheet("color: #C62828;")
        lay.addWidget(self.message)
        self.refresh()

    def set_rule(self, key):
        i = self.rule.findData(key)
        if i >= 0 and i != self.rule.currentIndex():
            self.rule.setCurrentIndex(i)

    def refresh(self):
        c = self.collector
        mark = "✔" if c.valid else "✱"
        text = f"{mark} {c.status()}"
        if self.status.text() != text:
            self.status.setText(text)
            self.status.setStyleSheet("color: #1B7F3A;" if c.valid else "color: #C62828;")
        tip = "\n".join(p.label for p in c.items) or c.problem()
        if self.status.toolTip() != tip:
            self.status.setToolTip(tip)
        refused = f"Refused {c.rejected[-1][0]}: {c.rejected[-1][1]}" if c.rejected else ""
        if self.message.text() != refused:
            self.message.setText(refused)
        self.message.setVisible(bool(refused))


class CommandBox(QtWidgets.QGroupBox):
    """NX's command dialog header: section, body, Boolean, the adapter's rows, what is not supported, and the
    error state."""

    def __init__(self, ctl, s):
        super().__init__(s.adapter.name)
        self.ctl = ctl
        self.setObjectName("NXCommandBox")
        form = QtWidgets.QFormLayout(self)
        self.section = QtWidgets.QLabel()
        self.section.setObjectName("nxSection")
        self.collector = selection_core.Collector("Select Curve", ["curve", "sketch"], minimum=1,
                                                  command=s.adapter.name)
        # The Section collector is a line, not collector_ui.CollectorWidget: with that widget in the box, typed values
        # in FreeCAD's panel below were lost (measured in tutorial A: the main window was no longer active when the
        # length was typed; without the widget it was). The curves are in the line's tooltip.
        self.curves = SectionLine(self.collector, self)
        self.curves.rule.activated.connect(
            lambda i: selection_filter.manager().set_curve_rule(
                self.curves.rule.itemData(i), command=s.adapter.name))
        self.body = QtWidgets.QComboBox()
        self.body.setObjectName("nxBody")
        self.body.setToolTip("Body: the target body the Boolean combines with (None makes a new body)")
        self.body.activated.connect(lambda i: self.ctl.change_target(self.body.itemData(i)))
        if s.edit:
            self.body.setEnabled(False)
            self.body.setToolTip("Changing the target body of an existing feature is not offered: delete "
                                 "it and extrude again")
        self.boolean = QtWidgets.QComboBox()
        self.boolean.setObjectName("nxBoolean")
        for i, (key, label) in enumerate(core.BOOLEANS):
            self.boolean.addItem(label, key)
            if s.edit and key in ("new_body", "intersect"):
                # on edit only Unite <-> Subtract swap in place (command_core.swap_plan)
                self.boolean.setItemData(i, f"Changing an existing feature to {label} is not offered: it "
                                            "would move it to another Body or wrap it in a Boolean",
                                         Qt.ToolTipRole)
                try:
                    self.boolean.model().item(i).setEnabled(False)
                except Exception:
                    self.boolean.setItemData(i, 0, Qt.UserRole - 1)
        if s.edit and (s.mode in ("intersect", "new_body") or s.body_type == "sheet"):
            # None: the first solid of its Body, or a sheet; swap_plan refuses every other choice
            self.boolean.setEnabled(False)
            self.boolean.setToolTip("Changing the Boolean of an Intersect, a Sheet or the first solid of its Body "
                                    "is not offered: delete it and extrude again")
        self.boolean.activated.connect(self._activated)
        self.note = QtWidgets.QLabel(s.adapter.NOTE)
        self.note.setToolTip(core.options_tooltip(s.adapter.OPTIONS, s.adapter.TIP_NOTE))
        self.note.setObjectName("nxUnsupported")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #5A5A5A;")
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("nxStatus")
        self.status.setWordWrap(True)
        form.addRow("Section", self.section)
        form.addRow(self.curves)
        form.addRow("Body", self.body)
        form.addRow("Boolean", self.boolean)
        s.adapter.rows(self, form, s)
        form.addRow(self.note)
        form.addRow(self.status)
        self.refresh(s)

    def _activated(self, index):
        self.ctl.change_boolean(self.boolean.itemData(index))

    def refresh(self, s):
        self.section.setText(s.section_text())
        c = self.collector
        c.items = []
        if s.sketch is not None:
            subs = [""] if s.edges is None else s.edges
            for e in subs:
                label = f"{e} of {s.sketch.Label}" if e else f"{s.sketch.Label} (all curves)"
                c.items.append(selection_core.Pick(s.doc.Name, s.sketch.Name, e, "curve" if e else "sketch",
                                                   label=label))
        self.curves.set_rule(selection_filter.manager().curve_rule)
        self.curves.refresh()
        f = s.result()
        body = body_of(f) if f is not None else None
        items = [(None, "New body")] + [(name, label) for name, label, _solid in s.candidates]
        if body is not None and body.Name not in [name for name, _label in items]:
            items.append((body.Name, body.Label + " (new)"))
        if [(self.body.itemData(i), self.body.itemText(i)) for i in range(self.body.count())] != items:
            self.body.blockSignals(True)
            self.body.clear()
            for name, label in items:
                self.body.addItem(label, name)
            self.body.blockSignals(False)
        chosen = s.target_name if s.mode != "new_body" else (body.Name if body is not None else None)
        i = self.body.findData(chosen)
        if i >= 0 and self.body.currentIndex() != i:
            self.body.blockSignals(True)
            self.body.setCurrentIndex(i)
            self.body.blockSignals(False)
        i = self.boolean.findData(s.mode)
        if i >= 0 and self.boolean.currentIndex() != i:
            self.boolean.setCurrentIndex(i)
        s.adapter.refresh(self, s)
        if s.error:
            kind, text = "error", s.error
        elif s.warnings:
            kind, text = "warning", "; ".join(s.warnings)
        else:
            label = "None (a new body)" if s.mode == "new_body" else core.LABELS.get(s.mode, s.mode)
            kind, text = "ok", f"{label}: ready (OK or MB2 commits one undo step)"
        self.status.setText(text)
        self.status.setStyleSheet(STYLE[kind])


class _CancelFilter(QtCore.QObject):
    """Cancel and Esc go to the controller, not to PartDesign's reject().

    FreeCAD 1.1.0's TaskDlgFeatureParameters::reject() takes the feature's Body before it aborts the
    transaction and reads that Body's Tip afterwards when the feature had no previous one. For a New Body
    extrude the abort has just deleted that Body. The controller aborts the same way, without that read."""

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl

    @staticmethod
    def _in_popup(obj):
        """Esc meant for an open list or menu (it closes that): only when the key goes to the popup itself. A
        popup left registered elsewhere (measured: the Command Finder's completer) must not swallow Cancel."""
        popup = QtWidgets.QApplication.activePopupWidget()
        if popup is None or not isinstance(obj, QtWidgets.QWidget):
            return False
        return obj is popup or popup.isAncestorOf(obj)

    EVENTS = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease,
              QtCore.QEvent.KeyRelease, QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress)
    ESC = (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t not in self.EVENTS:                          # on the application: every event passes here
            return False
        s = self.ctl.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return False
        if any(obj is b for b in s.filtered[1:]):        # the panel's Cancel button
            if t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
                return True
            if t == QtCore.QEvent.MouseButtonRelease or (t == QtCore.QEvent.KeyRelease and ev.key() == Qt.Key_Space):
                QtCore.QTimer.singleShot(0, self.ctl.cancel)
                return True
            return False
        # Esc in the panel or the 3D view cancels, as NX's Esc does; Esc in a text field
        # elsewhere (the Command Finder, a quantity field outside the panel) is that
        # field's. A shortcut on Esc would take the key before the panel sees it
        # (measured: the edit was committed), so the shortcut override is claimed as well.
        # So is the release: while a feature is edited, FreeCAD's view answers it with an Esc
        # press of its own to the Tasks panel and a resetEdit() (ViewProvider::eventCallback).
        if t in self.ESC and ev.key() == Qt.Key_Escape \
                and not self._in_popup(obj) and QtWidgets.QApplication.activeModalWidget() is None \
                and esc_cancels(obj, roots=(s.box, s.anchor)):
            if t == QtCore.QEvent.ShortcutOverride:
                ev.accept()
            elif t == QtCore.QEvent.KeyPress:
                QtCore.QTimer.singleShot(0, self.ctl.cancel)
            return True
        return False


class _EscHeldOff(QtCore.QObject):
    """with _EscHeldOff(): a recompute that Esc does not stop.

    FreeCAD lets the event loop run between the steps of a slow recompute, and an Esc press arriving there (the key
    held down, or pressed again) makes it ask "Abort the operation?". After a cancelled command that question is about
    putting the model back. FreeCAD's progress is started here, around the recompute's own: that one then neither
    runs the event loop nor asks at its steps. Some of FreeCAD's geometry code still does both (checkAbort), so Esc is
    dropped too: this filter goes in after the progress bar's, and the last one installed sees a key first."""

    def __enter__(self):
        self.progress = App.Base.ProgressIndicator()
        self.progress.start("Cancelling...", 0)
        QtWidgets.QApplication.instance().installEventFilter(self)
        return self

    def __exit__(self, *_exc):
        QtWidgets.QApplication.instance().removeEventFilter(self)
        self.progress.stop()
        return False

    def eventFilter(self, _obj, ev):
        return ev.type() in _CancelFilter.ESC and ev.key() == Qt.Key_Escape


class _Observer:
    """Validate as soon as the backend recomputes the feature, before a following OK can be pressed."""

    def __init__(self, ctl):
        self.ctl = ctl

    def slotRecomputedObject(self, obj):
        s = self.ctl.session
        try:
            if s is not None and s.stage == "parameterize" and obj.Name in (s.feature_name, s.result_name) \
                    and obj.Document.Name == s.doc.Name:
                self.ctl.validate(force=True)
        except Exception:
            pass


class _SectionPicks:
    """The Section collector's ears: sketch curves picked while the command runs. The picks are handled after
    FreeCAD has finished the selection change (its panel may take a pick as its own reference first)."""

    def __init__(self, ctl):
        self.ctl = ctl

    def _queue(self, what, doc, obj, sub):
        s = self.ctl.session
        if s is None or s.picking or s.stage in ("committed", "cancelled", "failed") or _sketch_in_edit():
            return
        sp = sketch_pick(doc, obj, sub)
        self.ctl.log(f"pick {what} {obj}.{selection_core.plain(sub)} at {s.stage}: "
                     f"{(sp[0].Name, sp[1]) if sp is not None else 'not a sketch curve'}")
        if sp is None:
            return
        s.picks.append((what, sp[0], sp[1]))
        QtCore.QTimer.singleShot(0, self.ctl.take_picks)

    def addSelection(self, doc, obj, sub, _pnt=None):
        self._queue("add", doc, obj, sub)

    def removeSelection(self, doc, obj, sub):
        self._queue("remove", doc, obj, sub)

    # a cleared selection is no deselection: FreeCAD clears it on a plain click and when a panel opens
    def setSelection(self, doc):
        pass

    def clearSelection(self, doc):
        pass


# --------------------------------------------------------------------------
# The controller
# --------------------------------------------------------------------------
class Controller:
    def __init__(self):
        self.session = None
        self.history = []                # one dict per ended command (read by the tutorial replay)
        self.timer = None
        self.observer = None
        self.cancel_filter = None
        self.picks = None
        self.trace = []                  # the last lifecycle events, for the Report view and the replay

    def log(self, text):
        import time
        self.trace = self.trace[-79:] + [f"{time.strftime('%H:%M:%S')} {text}"]

    # ---------------------------------------------------------- start
    def busy(self):
        return self.session is not None

    def _settle(self):
        """A command whose panel has just closed (OK, before the next poll) is finished first."""
        s = self.session
        if s is not None and s.stage == "parameterize" and not s.swapping and not self._dialog_open():
            self.log("settle: the previous panel closed before the poll noticed")
            self._finish(force=True)

    def cue_text(self):
        """The cue line while Extrude/Revolve runs: its section step, then ready/error."""
        s = self.session
        if s is None or s.stage in ("committed", "cancelled", "failed"):
            return ""
        name = s.adapter.name
        if s.stage == "select":
            return (f"{name}: select sketch plane, or select curve for the "
                    f"{name.lower()} section")
        count = len(s.edges) if s.edges is not None else (1 if s.sketch is not None else 0)
        if s.error:
            return selection_core.cue_for(name, "section", count, 1, error=s.error)
        return selection_core.cue_for(name, "section", count, 1, ready=True)

    def _activate_intent(self, s):
        selection_filter.manager().activate_command(s.adapter.name, {"curve": "inferred"})
        selection_filter.manager().push_cue(self.cue_text)

    def begin(self, adapter, requested=None):
        """select: with a section selected go straight on; otherwise sketch first (NX: sketch in the command), and
        a sketch curve picked meanwhile is taken as the section instead."""
        self._settle()
        if self.session is not None:
            self._end("cancelled", "replaced by a new command")
        s = Session(adapter, requested)
        if s.doc is None:
            return False
        self.session = s
        self._activate_intent(s)
        return self._guarded(s, self._begin)

    @staticmethod
    def _own_transaction(s):
        """The active transaction is the one this session opened (by name; FreeCAD
        exposes no stronger identity). A foreign transaction is never closed."""
        try:
            active = App.getActiveTransaction()
        except Exception:
            return False
        return active is not None and getattr(s, "transaction", None) is not None \
            and active == s.transaction

    def _close_own_transaction(self, s, abort):
        if self._own_transaction(s):
            App.closeActiveTransaction(abort)
            s.transaction = None
            return True
        return False

    def _guarded(self, s, start):
        """Run a command's start; a failure before its panel opens ends the command (failed, with the reason)
        instead of leaving the controller busy with a command that never opened."""
        try:
            return start(s)
        except Exception as e:
            import traceback
            reason = f"{s.adapter.name} could not start: {type(e).__name__}: {e}"
            App.Console.PrintError(f"NXStyle: {reason}\n{traceback.format_exc()}")
            self.log(reason)
            if self.session is s:
                try:
                    # nothing of a command that never opened stays; a foreign
                    # transaction that became active meanwhile is left alone
                    self._close_own_transaction(s, True)
                except Exception:
                    pass
                s.error = reason
                if s.stage == "parameterize":                # the panel it opened goes too
                    self._close_panel()
                from . import commands
                if commands.pending_feature["command"] == self._section_done:
                    commands.pending_feature["command"] = None
                self._end("failed", reason)
            return False

    def _begin(self, s):
        adapter = s.adapter
        self._suspend_gate()
        self._start_timer()
        self._listen()
        section = adapter.preselected_section()
        self.log(f"begin {adapter.name} ({s.requested or 'inferred'}): {len(s.selection)} selected, "
                 f"section {section.sketch.Name if section is not None else None} "
                 f"{'whole' if section is None or section.edges is None else len(section.edges)}")
        if section is not None:
            if section.refused:
                s.notice = f"{', '.join(section.refused)} left out: {core.SECTION_ONE_SKETCH}"
            return self._parameterize(section.sketch, section.edges)
        from . import commands
        commands.pending_feature["command"] = self._section_done
        commands.pending_feature["sketch"] = None
        commands.pending_feature["support"] = None
        self._ensure_work_body(s)
        before = {o.Name for o in s.doc.Objects}
        Gui.runCommand("PartDesign_NewSketch")
        try:
            edited = Gui.ActiveDocument.getInEdit()
        except Exception:
            edited = None
        made = _new_sketches(s.doc, before)
        dialog = bool(Gui.Control.activeDialog())
        if made and edited is None and dialog:
            # FreeCAD 26.3: the sketch is made first and its Attachment panel asks for the plane. It is this
            # command's plane pick; a sketch curve picked meanwhile is still the section (take_picks)
            s.attaching = made[0].Name
            _status(f"{adapter.name}: pick the sketch plane in FreeCAD's Attachment panel and press OK, "
                    "or pick curves of a sketch for the section")
        self.log(f"select: PartDesign_NewSketch gave {edited.Object.Name if edited is not None else 'no edit'}, "
                 f"dialog {dialog}, made {[o.Name for o in made]}"
                 f"{', attachment first' if s.attaching else ''}")
        return True

    def _ensure_work_body(self, s):
        """FreeCAD's sketch command needs an active Body once a part has several, and stops with an 'Active Body
        Required' message otherwise (after an undo removed the active one, for example). NX has no such step:
        take the Body this controller last worked on in the part, else the first."""
        try:
            view = Gui.getDocument(s.doc.Name).ActiveView
            if view.getActiveObject("pdbody") is not None:
                return
        except Exception:
            return
        bodies = [o for o in s.doc.Objects if o.isDerivedFrom("PartDesign::Body")]
        if len(bodies) < 2:
            return                       # FreeCAD takes a lone Body by itself
        names = [r.get("body") for r in reversed(self.history) if r.get("document") == s.doc.Name]
        body = next((s.doc.getObject(n) for n in names if n and s.doc.getObject(n) is not None), bodies[0])
        view.setActiveObject("pdbody", body)
        s.active_body = body
        self.log(f"no active Body: {body.Name} made active for the sketch")
        _status(f"{s.adapter.name}: no Body was active; {body.Label} is now")

    def _section_done(self, sketch):
        """Called when the sketch made inside the command is finished (None: cancelled or left empty)."""
        self.log(f"section done: {sketch.Name if sketch is not None else None}")
        if self.session is None or self.session.stage != "select":
            return False
        if sketch is None:
            self._end("cancelled", "no section: the sketch was cancelled or left empty")
            return False
        return self._guarded(self.session, lambda s: self._parameterize(sketch))

    def _plan(self, s, mode):
        """The plan for mode with the session's target body and body type (command_core.plan_feature)."""
        label = s.sketch_body.Label if s.sketch_body is not None else "the Body"
        target = target_label = None
        target_solid = None
        if mode != "new_body" and s.target_name is not None:
            if s.sketch_body is not None and s.target_name == s.sketch_body.Name:
                target = "sketch"
            else:
                body = s.doc.getObject(s.target_name)
                target, target_label = s.target_name, body.Label if body is not None else s.target_name
                target_solid = solid_tip(body) is not None
        return s.adapter.plan(mode, s.has_body, s.has_solid, label, target=target,
                              target_solid=target_solid, target_label=target_label, body_type=s.body_type)

    def _parameterize(self, sketch, edges=None):
        s = self.session
        s.sketch, s.doc, s.edges = sketch, sketch.Document, (list(edges) if edges is not None else None)
        s.sketch_body = body_of(sketch)
        s.has_body = s.sketch_body is not None
        s.has_solid = solid_tip(s.sketch_body) is not None
        s.candidates = _candidates(s.doc, s.sketch_body)
        s.target_name = core.infer_target([(name, solid) for name, _label, solid in s.candidates],
                                          s.sketch_body.Name if s.sketch_body is not None else None)
        s.remember_visibility(sketch, solid_tip(s.sketch_body))
        inferred = "unite" if s.target_name is not None else "new_body"
        s.mode = core.infer_boolean(s.requested, s.target_name is not None, s.target_name is not None)
        try:
            plan = self._plan(s, s.mode)
        except core.CommandError as e:
            # the requested Boolean cannot be built (Subtract with nothing to cut): start with what NX would
            # infer, and say so in the panel
            s.notice = f"{e}; started as {core.LABELS[inferred]}"
            s.mode = inferred
            plan = self._plan(s, s.mode)
        return self._build(plan)

    def _build(self, plan):
        s = self.session
        # The backend's recompute runs the event loop (FreeCAD's progress bar), so the poll can fire before the
        # panel opens. In 'select' it read the section handed over as missing (measured: tutorial AJ's Subtract
        # ended 'cancelled ... no section' in 4 of 6 runs, and the build then opened a panel for the ended command);
        # in 'parameterize' it would read the panel as closed.
        s.stage = "build"
        s.undo_names = list(s.doc.UndoNames)     # the sketch made inside the command has its own undo steps
        App.setActiveTransaction(s.adapter.name, True)
        s.transaction = App.getActiveTransaction()
        try:
            feature, result = s.adapter.build(s, plan)
        except Exception as e:
            self._close_own_transaction(s, True)
            self._end("failed", f"{s.adapter.name} could not start: {e}")
            return False
        s.feature_name, s.result_name = feature.Name, result.Name
        s.body = body_of(result)
        base = getattr(result, "BaseFeature", None) or getattr(feature, "BaseFeature", None)
        s.base_volume, s.base_solids = _volume(base), len(_solids(base))
        s.stage = "parameterize"
        s.key = None
        self._watch()
        Gui.getDocument(s.doc.Name).setEdit(feature, 0)
        QtCore.QTimer.singleShot(0, self._attach)
        return True

    def edit(self, adapter, feature):
        """edit: reopen an existing feature in the same panel, in its own undo transaction. The Boolean
        (Common) wrapper of an Intersect opens its tool feature, as the primitives' editable() does."""
        self._settle()
        if self.session is not None:
            return False
        if feature is not None and feature.TypeId == "PartDesign::Boolean" \
                and getattr(feature, "Type", "") == "Common" and len(getattr(feature, "Group", [])) == 1:
            tool = feature.Group[0]
            tip = getattr(tool, "Tip", None)
            if tip is not None and adapter.accepts(tip):
                feature = tip
        s = Session(adapter, feature=feature)
        self.session = s
        self._activate_intent(s)
        return self._guarded(s, lambda s: self._edit(s, feature))

    def _edit(self, s, feature):
        adapter = s.adapter
        s.body = s.sketch_body = body_of(feature)
        link = getattr(feature, "Profile", None) or getattr(feature, "Base", None)
        if link is not None and not isinstance(link, (list, tuple)):
            link = (link, [])                     # a Part::Extrusion's Base is the object itself
        prof = link[0] if link else None
        subs = [e for e in (link[1] if prof is not None else []) if e]
        s.sketch = prof
        if prof is not None and prof.TypeId == "PartDesign::SubShapeBinder" and prof.Support:
            try:
                parent, bsubs = prof.Support[0]
                s.sketch = parent.getSubObject(bsubs[0], 1) if bsubs and bsubs[0] else parent
                subs = [b.split(".")[-1] for b in bsubs if b.split(".")[-1]]
                s.sketch_body = body_of(s.sketch)
            except Exception:
                pass
        s.edges = core.sort_edges(subs) if subs else None
        s.mode = adapter.mode_of(feature)
        wrapper = _common_of(body_of(feature))
        s.result_name = wrapper.Name if wrapper is not None else feature.Name
        target = body_of(wrapper) if wrapper is not None else body_of(feature)
        s.target_name = target.Name if target is not None and s.mode != "new_body" else None
        s.candidates = _candidates(s.doc, s.sketch_body)
        if target is not None and target.Name not in [name for name, _l, _s in s.candidates]:
            s.candidates.append((target.Name, target.Label, solid_tip(target) is not None))
        s.has_body = s.sketch_body is not None
        s.has_solid = solid_tip(s.sketch_body) is not None
        adapter.read(s, feature)
        result = s.result()
        base = getattr(result, "BaseFeature", None) or getattr(feature, "BaseFeature", None)
        s.base_volume, s.base_solids = _volume(base), len(_solids(base))
        s.remember_visibility(feature, result, base, prof, s.sketch)
        self._suspend_gate()
        self._start_timer()
        self._listen()
        App.setActiveTransaction("Edit " + adapter.name, True)
        s.transaction = App.getActiveTransaction()
        s.stage = "parameterize"
        self._watch()
        Gui.getDocument(s.doc.Name).setEdit(feature, 0)
        QtCore.QTimer.singleShot(0, self._attach)
        return True

    # ---------------------------------------------------------- section picks
    def _listen(self):
        if self.picks is None:
            self.picks = _SectionPicks(self)
            Gui.Selection.addObserver(self.picks)

    def _unlisten(self):
        if self.picks is not None:
            try:
                Gui.Selection.removeObserver(self.picks)
            except Exception:
                pass
            self.picks = None

    def take_picks(self):
        """Sketch curves picked while the command runs: into the section (or, for Revolve's Line…, the axis)."""
        s = self.session
        if s is None or not s.picks:
            return
        if s.stage == "select":
            what, sketch, element = s.picks.pop(0)
            from . import commands
            # only while FreeCAD asks for the plane: once the command's own sketch exists, finishing it selects
            # that sketch (measured in tutorial AE), and the sketch-first path carries on with it
            if what != "add" or commands.pending_feature["sketch"] is not None or not _plane_pick_open(s):
                s.picks.clear()
                return
            self._switch_to_section(s, sketch, expand(sketch, element, selection_filter.manager().curve_rule))
            return
        if s.stage != "parameterize" or s.swapping or not _alive(s.box):
            return                                       # kept until the panel is up (_attach takes them)
        f = s.feature()
        rule = selection_filter.manager().curve_rule
        changed, refused, rehighlight = False, [], False
        while s.picks:
            what, sketch, element = s.picks.pop(0)
            if s.axis_pick and what == "add" and element:
                self._axis_line(s, sketch, element)
                return
            ref = getattr(f, "ReferenceAxis", None) if f is not None else None
            if ref and ref[0] is sketch and element and list(ref[1]) == [element]:
                continue                                 # FreeCAD's 'Select reference…' took it as the axis
            if sketch is not s.sketch:
                if what == "add":
                    refused.append(sketch.Label)
                continue
            if what == "add":
                if not element and rule != "inferred" and s.edges:
                    # the whole sketch picked while collecting curves: a click on a curve that is already selected
                    # (the section's highlight) selects FreeCAD's whole object (measured: 'clear', 'add Sketch.').
                    # Only Inferred Curves turns a curve section into the whole sketch; the highlight comes back
                    self.log("whole sketch picked during a curve section: left out (Curve Rule is not Inferred)")
                    _status(f"{s.adapter.name}: the whole sketch is taken with the Curve Rule on Inferred Curves")
                    rehighlight = True
                    continue
                curves = expand(sketch, element, rule)
                new = None if curves is None else core.add_to_section(s.edges, curves)
                if new == s.edges:
                    continue
                s.edges, changed = new, True
            elif s.edges is not None and element in s.edges:
                s.edges, changed = core.remove_from_section(s.edges, [element]), True
        for label in refused:
            self.box_reject(s, f"a curve of {label}", core.SECTION_ONE_SKETCH)
        if changed:
            self.log(f"section: {s.section_text()} {s.edges if s.edges is not None else 'whole'}")
            if s.edges is None or s.edges:
                s.adapter.apply_section(s, f)
                if s.edges is None and s.sketch.ViewObject is not None:
                    s.sketch.ViewObject.Visibility = False
            self._highlight(s)
            s.key = None
            self.validate(force=True)
        elif rehighlight:
            self._highlight(s)

    def box_reject(self, s, label, reason):
        if _alive(s.box):
            s.box.collector.reject(label, reason)
            s.box.curves.refresh()
        _status(f"{s.adapter.name}: {label} refused: {reason}")

    def _highlight(self, s):
        """The section's curves stay selected, so they show as NX's section does; a sketch used whole is hidden."""
        if s.edges is None or s.sketch is None:
            return
        s.picking = True
        try:
            if s.sketch.ViewObject is not None and not s.sketch.ViewObject.Visibility:
                s.sketch.ViewObject.Visibility = True
            Gui.Selection.clearSelection()
            for e in s.edges:
                if s.sketch_body is not None:
                    Gui.Selection.addSelection(s.doc.Name, s.sketch_body.Name, f"{s.sketch.Name}.{e}")
                else:
                    Gui.Selection.addSelection(s.doc.Name, s.sketch.Name, e)
        except Exception as e:
            self.log(f"highlight: {e}")
        finally:
            s.picking = False

    @staticmethod
    def _highlighted(s):
        """The selection is the section's highlight and nothing else."""
        try:
            got = set()
            for x in Gui.Selection.getSelectionEx("", 0):
                for sub in (x.SubElementNames or ("",)):
                    sp = sketch_pick(x.DocumentName, x.ObjectName, sub)
                    if sp is None or sp[0] is not s.sketch:
                        return False
                    got.add(sp[1])
            return got == set(s.edges)
        except Exception:
            return False

    def _switch_to_section(self, s, sketch, edges):
        """A sketch curve picked while FreeCAD asks for the plane of a new sketch: it is NX's Section collector
        taking a curve, not a plane. FreeCAD's plane pick is cancelled and the command builds from the curves."""
        from . import commands
        s.stage = "switching"
        commands.pending_feature["command"] = None
        self.log(f"select: {sketch.Name} {edges if edges is not None else 'whole'} picked instead of a plane")
        self._press_cancel()
        self._after_panel(lambda: self._guarded(s, lambda s: self._parameterize(sketch, edges)))

    @staticmethod
    def _press_cancel():
        b = dialog_button(QtWidgets.QDialogButtonBox.Cancel)
        if b is not None and b.isVisible() and b.isEnabled():
            b.click()
            return
        try:
            if Gui.Control.activeDialog():
                Gui.Control.closeDialog()
        except Exception:
            pass

    def _after_panel(self, then, tries=0):
        """then(), once no task panel is open and nothing is in edit (at most two seconds)."""
        s = self.session
        if s is None:
            return
        try:
            busy = bool(Gui.Control.activeDialog()) or Gui.getDocument(s.doc.Name).getInEdit() is not None
        except Exception:
            busy = False
        if busy and tries < 40:
            QtCore.QTimer.singleShot(50, lambda: self._after_panel(then, tries + 1))
            return
        then()

    # ---------------------------------------------------------- Boolean, axis, limits
    def change_boolean(self, mode):
        """A Boolean chosen in the box. While creating: rebuild with the matching backend feature, in a new
        transaction (the first one is aborted, so nothing of it is left). On edit: Unite and Subtract swap
        the feature in place (command_core.swap_plan); None and Intersect are refused with the reason."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping or mode == s.mode:
            return False
        if s.edit:
            return self._swap_boolean(mode)
        if mode != "new_body" and s.target_name is None:
            s.target_name = core.infer_target([(n, solid) for n, _l, solid in s.candidates],
                                              s.sketch_body.Name if s.sketch_body is not None else None)
        try:
            plan = self._plan(s, mode)
        except core.CommandError as e:
            s.notice = f"{core.LABELS.get(mode, mode)} refused: {e}"
            s.key = None
            self.validate(force=True)
            return False
        self._restart(mode, plan)
        return True

    def change_target(self, name):
        """Another target Body chosen in the box: rebuild in it, as for a change of Boolean. New body is
        Boolean None. On edit a new target is refused (the feature would move to another Body)."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return False
        if name is None:
            return self.change_boolean("new_body")
        if s.edit:
            s.notice = ("Changing the target body of an existing feature is not offered: delete it and "
                        "extrude again")
            s.key = None
            self.validate(force=True)
            return False
        if name == s.target_name and s.mode != "new_body":
            return False
        mode = s.mode if s.mode != "new_body" else "unite"
        old, s.target_name = s.target_name, name
        try:
            plan = self._plan(s, mode)
        except core.CommandError as e:
            s.target_name = old
            s.notice = f"Target refused: {e}"
            s.key = None
            self.validate(force=True)
            return False
        self._restart(mode, plan)
        return True

    def change_body_type(self, body_type):
        """Extrude Body Type Solid/Sheet chosen in the box: rebuild (Sheet is Boolean None only)."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping or body_type == s.body_type:
            return False
        if s.edit:
            s.notice = "Changing the Body type of an existing Extrude is not offered: delete it and extrude again"
            s.key = None
            self.validate(force=True)
            return False
        if body_type == "sheet" and s.edges:
            s.notice = f"Body Type refused: {core.SHEET_CURVES}"
            s.key = None
            self.validate(force=True)
            return False
        old, s.body_type = s.body_type, body_type
        try:
            plan = self._plan(s, s.mode)
        except core.CommandError as e:
            s.body_type = old
            s.notice = f"Body Type refused: {e}"
            s.key = None
            self.validate(force=True)
            return False
        self._restart(s.mode, plan)
        return True

    def change_extrude_limits(self, start, end):
        """Extrude Start or End typed in the box; they go into FreeCAD's panel as typed there. An invalid
        pair (both on one side of the sketch plane) stays in the box as typed, with the error blocking OK,
        until the other limit makes it valid. A Sheet's properties are set directly, with the panel
        overwrite risk stated, because Part's panel fields are not known here."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return False
        if (start, end) == tuple(s.extrude_limits) and not s.limit_error:
            return False
        try:
            lim = core.extrude_limits(start, end)
        except core.CommandError as e:
            s.limit_error, s.extrude_typed = str(e), (float(start), float(end))
            s.key = None
            self.validate(force=True)
            return False
        s.limit_error, s.extrude_limits, s.extrude_typed = None, (float(start), float(end)), None
        s.extrude_set = True
        f = s.feature()
        if f is not None and s.body_type == "sheet":
            s.adapter.sheet_limits(f, lim)
            s.adapter.sheet_draft(f, s.draft)          # which side each angle tapers follows the limits
            s.doc.recompute()
            s.notice = ("Sheet limits are set on the feature: Part's panel below may overwrite them on OK; "
                        "check its length fields before committing")
        elif f is None or not s.adapter.drive_limits(s, f, lim):
            s.limit_error = "FreeCAD's length fields were not found: type the limits in its panel below"
        self.log(f"extrude limits: {start:g}..{end:g} -> {lim}")
        s.key = None
        self.validate(force=True)
        return True

    def change_draft(self, angle, angle2=None):
        """Extrude Draft angle typed in the box: into FreeCAD's taper field, as typed there."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return False
        f = s.feature()
        if angle2 is None:
            angle2 = s.draft[1]
        try:
            draft = core.validate_draft(angle, angle2)
        except core.CommandError as e:
            s.draft_error = str(e)
            s.key = None
            self.validate(force=True)
            return False
        s.draft_error, s.draft, s.draft_set = None, draft, True
        if f is not None and s.body_type == "sheet":
            s.adapter.sheet_draft(f, draft)
            s.doc.recompute()
            s.notice = ("Sheet draft is set on the feature: Part's panel below may overwrite it on OK; "
                        "check its taper field before committing")
        elif f is not None:
            driven, note = s.adapter.drive_draft(s, f, draft)
            if not driven:
                s.draft_error = "FreeCAD's taper field was not found: type the draft angle in its panel below"
            elif note:
                s.notice = note
        self.log(f"draft: {draft}")
        s.key = None
        self.validate(force=True)
        return True

    @staticmethod
    def _referencing(s, feature):
        """Labels of objects that refer to feature other than through the Body chain (group, tip, the next
        feature's BaseFeature): a dressup's Base link and the like, which a Boolean swap would break."""
        body = body_of(feature)
        out = []
        for o in s.doc.Objects:
            if o is feature or o is body:
                continue
            for prop in getattr(o, "PropertiesList", []):
                if prop == "BaseFeature":
                    continue
                try:
                    value = getattr(o, prop)
                except Exception:
                    continue
                links = []
                if hasattr(value, "TypeId"):
                    links = [value]
                elif isinstance(value, (list, tuple)):
                    links = [v[0] if isinstance(v, (list, tuple)) and v else v for v in value]
                if any(link is feature for link in links):
                    out.append(o.Label)
                    break
            else:
                for _path, expr in getattr(o, "ExpressionEngine", []) or []:
                    if feature.Name in expr:
                        out.append(o.Label)
                        break
        return sorted(set(out))

    def _swap_boolean(self, mode):
        """Edit: Unite <-> Subtract by replacing the feature in the same Body and transaction, rewiring the
        next feature, the Tip and the group order, then reopening the panel on the replacement. Cancel
        afterwards aborts the edit transaction, which restores the old feature."""
        s = self.session
        f = s.feature()
        if f is None:
            return False
        try:
            plan = core.swap_plan(f.TypeId, mode, referencing=self._referencing(s, f),
                                  common=_common_of(body_of(f)) is not None,
                                  has_base=getattr(f, "BaseFeature", None) is not None)
        except core.CommandError as e:
            s.notice = f"{core.LABELS.get(mode, mode)} refused: {e}"
            s.key = None
            self.validate(force=True)
            return False
        s.swapping = True
        self._remove_box()
        self._close_panel()
        self._after_panel(lambda: self._do_swap(mode, plan))
        return True

    def _do_swap(self, mode, plan):
        s = self.session
        if s is None:
            return
        old = s.feature()
        body = body_of(old)
        try:
            group = list(body.Group)
            tip = body.Tip
            following = [o for o in group if getattr(o, "BaseFeature", None) is old]
            new = body.newObject(plan["feature"], plan["feature"].split("::")[-1])
            new.Label = old.Label
            for prop in plan["copy"]:
                if prop in old.PropertiesList and _writable(new, prop):
                    try:
                        setattr(new, prop, getattr(old, prop))
                    except Exception:
                        pass
            if getattr(new, "UseCustomVector", False) and _cuts(new.TypeId) != _cuts(old.TypeId):
                new.Direction = -new.Direction          # the binder's direction, as the default ones differ
            for o in following:
                o.BaseFeature = new
            body.Group = [new if o is old else o for o in group]
            body.Tip = new if tip is old else tip
            s.feature_name = s.result_name = new.Name
            s.mode, s.notice, s.error, s.warnings = mode, None, None, []
            s.doc.removeObject(old.Name)
            s.doc.recompute()
            base = getattr(new, "BaseFeature", None)
            s.base_volume, s.base_solids = _volume(base), len(_solids(base))
        except Exception as e:
            s.error = f"changing the Boolean failed: {e}; Cancel restores the feature as it was"
            self.log(s.error)
        s.swapping = False
        s.stage = "parameterize"
        s.key = None
        f = s.feature()
        if f is not None:
            Gui.getDocument(s.doc.Name).setEdit(f, 0)
            QtCore.QTimer.singleShot(0, self._attach)

    def _restart(self, mode, plan, sync=True):
        """sync: False when the caller has already read FreeCAD's panel and then set a new value: reading it
        again would put the old feature's value back."""
        s = self.session
        f = s.feature()
        if f is not None and sync:
            s.adapter.sync(s, f)                 # the box's limits/draft follow the panel into the rebuild
        s.carried = s.adapter.carry(f) if f is not None else {}
        s.swapping = True
        self._remove_box()
        self._abort()                                    # nothing of the first backend is left
        self._close_panel()
        self._restore_visibility(s)
        self._rebuild(mode, plan, 0)

    def change_axis(self, vector=None, point=None):
        """Revolve: Specify Vector or Specify Point changed in the box. FreeCAD's panel takes an axis only from
        its own list or from the feature it opens with, so the command is rebuilt with the new axis."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping or s.edit or vector == "other":
            return False
        f = s.feature()
        if f is not None:
            s.adapter.sync(s, f)                 # what FreeCAD's panel changed, before the box's new value
        axis = {"vector": vector or s.axis["vector"], "point": tuple(point) if point is not None else s.axis["point"]}
        if axis == s.axis:
            return False
        try:
            core.revolve_axis(axis["vector"], axis["point"])
        except core.CommandError as e:
            s.axis_error = str(e)
            self.validate(force=True)
            return False
        s.axis, s.axis_error, s.axis_pick = axis, None, False
        self.log(f"axis: {axis}")
        self._restart(s.mode, self._plan(s, s.mode), sync=False)
        return True

    def change_limits(self, start, end):
        """Revolve: Start or End angle typed in the box; they go into FreeCAD's panel as typed there. A pair that is
        not valid yet (Start -45 typed while End is still 360) stays in the box as typed, with the error blocking
        OK, until the other angle makes it valid; FreeCAD's panel keeps the last valid one meanwhile."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return False
        if (start, end) == tuple(s.limits) and not s.limit_error:
            return False
        try:
            lim = core.revolve_limits(start, end)
        except core.CommandError as e:
            s.limit_error, s.limits_typed = str(e), (float(start), float(end))
            s.key = None
            self.validate(force=True)
            return False
        s.limit_error, s.limits, s.limits_typed = None, (float(start), float(end)), None
        f = s.feature()
        reversed_ = s.adapter.axis_reversed(s) != lim["flip"]
        if f is None or not s.adapter.drive(s, f, lim, reversed_):
            s.limit_error = "FreeCAD's angle fields were not found: type the angles in its panel below"
        self.log(f"limits: {start:g}..{end:g} -> {lim}")
        s.key = None
        self.validate(force=True)
        return True

    def pick_axis_line(self, on):
        s = self.session
        if s is None or s.stage != "parameterize":
            return
        s.axis_pick = bool(on)
        if on:
            _status("Revolve: pick a line of the sketch as the axis")

    def _axis_line(self, s, sketch, element):
        if sketch is not s.sketch or not is_line(sketch, element):
            s.axis_pick = False
            self.box_reject(s, f"{element} of {sketch.Label}", "the axis is a straight line of the section's sketch")
            self._show()
            return
        self.change_axis(f"line:{element}", (0.0, 0.0, 0.0))

    def cancel(self):
        """cancel: abort the command's transaction (previews and new bodies go), then close the panel."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return
        s.cancelled = True
        self._remove_box()
        self._abort()
        self._close_panel()
        if self.session is s:            # closing the panel may run the event loop, and _poll finish it there (26.3)
            self._finish()

    def _abort(self):
        """Abort before resetEdit(): leaving edit mode commits the transaction that was open when editing
        began (that is how PartDesign's own OK commits). PartDesign's Cancel aborts first too."""
        s = self.session
        try:
            if App.getActiveTransaction() is not None and not self._close_own_transaction(s, True):
                s.error = "another transaction is active; this command's preview was left to it"
            with _EscHeldOff():
                s.doc.recompute()
        except Exception as e:
            s.error = f"abort failed: {e}"

    def _close_panel(self):
        s = self.session
        anchor = s.anchor
        self._remove_box()
        own = False
        try:
            gdoc = Gui.getDocument(s.doc.Name)
            in_edit = gdoc.getInEdit()
            if in_edit is not None and getattr(in_edit, "Object", None) is not None \
                    and in_edit.Object.Name == s.feature_name:
                own = True
                gdoc.resetEdit()
        except Exception:
            pass
        # close the dialog only when it is still this command's (its content holds
        # the anchor, or the feature was in edit); a foreign dialog stays open
        if not own and _alive(anchor):
            w = anchor
            while w is not None:
                if w.objectName() == "Tasks":
                    own = True
                    break
                w = w.parentWidget()
        try:
            if own and Gui.Control.activeDialog():
                Gui.Control.closeDialog()
        except Exception:
            pass

    @staticmethod
    def _restore_visibility(s):
        for name, shown in s.visibility.items():
            o = s.doc.getObject(name)
            if o is not None and getattr(o, "ViewObject", None) is not None:
                o.ViewObject.Visibility = shown

    def _rebuild(self, mode, plan, tries):
        s = self.session
        if s is None:
            return
        busy = False
        try:
            busy = bool(Gui.Control.activeDialog()) or Gui.getDocument(s.doc.Name).getInEdit() is not None
        except Exception:
            pass
        if busy and tries < 40:
            QtCore.QTimer.singleShot(50, lambda: self._rebuild(mode, plan, tries + 1))
            return
        s.mode, s.swapping, s.notice, s.error, s.warnings = mode, False, None, None, []
        self._guarded(s, lambda s: self._build(plan))

    # ---------------------------------------------------------- panel
    def _dialog_content(self):
        try:
            dlg = Gui.Control.activeTaskDialog()
            return list(dlg.getDialogContent()) if dlg is not None else []
        except Exception:
            return []

    def _attach(self):
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping or _alive(s.box):
            return
        content = [w for w in self._dialog_content() if w is not None]
        if not content:
            return
        anchor = content[0]
        parent = anchor.parentWidget()
        lay = parent.layout() if parent is not None else None
        if lay is None:
            return
        s.anchor = anchor
        f = s.feature()
        if f is not None:
            s.adapter.sync(s, f)
        s.box = CommandBox(self, s)
        lay.insertWidget(max(lay.indexOf(anchor), 0), s.box)
        if self.cancel_filter is None:
            self.cancel_filter = _CancelFilter(self)
        try:
            Gui.Control.activeTaskDialog().setEscapeButtonEnabled(False)
        except Exception:
            pass
        s.filtered = [QtWidgets.QApplication.instance()]
        cancel = dialog_button(QtWidgets.QDialogButtonBox.Cancel, anchor)
        if cancel is not None:
            s.filtered.append(cancel)
        for w in s.filtered:
            w.installEventFilter(self.cancel_filter)
        for w in anchor.findChildren(QtWidgets.QAbstractSpinBox):
            name = w.objectName().lower()
            if any(n in name for n in s.adapter.LENGTH_FIELDS) and w.lineEdit() is not None:
                w.lineEdit().textEdited.connect(lambda text, n=w.objectName(): s.typed.__setitem__(n, text))
                w.editingFinished.connect(lambda w=w: self._read_back(w))
        self._highlight(s)
        s.key = None
        self.validate(force=True)
        if s.picks:                                      # picked while the panel was opening
            QtCore.QTimer.singleShot(0, self.take_picks)

    def _read_back(self, w):
        s = self.session
        if s is None or not _alive(w):
            return
        name = w.objectName()
        text = s.typed.get(name)
        read = w.property("rawValue")
        if text is None or not isinstance(read, (int, float)):
            return
        issue = core.read_back_issue(text, float(read), w.locale().decimalPoint())
        if issue:
            s.field_issues[name] = issue
        else:
            s.field_issues.pop(name, None)
        s.key = None
        self.validate(force=True)

    def _ok_button(self):
        s = self.session
        return dialog_button(QtWidgets.QDialogButtonBox.Ok, s.anchor if s is not None else None)

    def validate(self, force=False):
        """validate: the error state (blocks OK) and warnings (shown, do not block)."""
        s = self.session
        if s is None or s.stage != "parameterize" or s.swapping:
            return
        f = s.feature()
        if f is None:
            return
        result = s.result() or f
        props = s.adapter.KEY_PROPS + ("Profile", "Base")
        key = (tuple(str(getattr(f, p, "")) for p in props), str(f.State), str(getattr(result, "State", "")),
               tuple(s.edges or ()), s.limit_error, s.axis_error, s.draft_error, s.mode, s.target_name,
               s.body_type)
        if key == s.key and not force:
            self._show()
            return
        s.key = key
        s.adapter.sync(s, f)
        error, warnings = None, []
        section = core.section_problem(edge_records(s.sketch), s.edges) if s.sketch is not None else ""
        if section:
            error = f"Section: {section}"
        elif s.adapter.problem(s):
            error = s.adapter.problem(s)
        elif not f.isValid() or "Invalid" in f.State:
            error = f"FreeCAD cannot build it: {f.getStatusString() or 'invalid parameters'}"
        elif result is not f and (not result.isValid() or "Invalid" in result.State):
            # an Intersect whose tool misses the target often lands here, before the volume check below
            if s.mode == "intersect":
                error = core.result_check("intersect", s.base_volume, 0.0, s.base_solids, 0,
                                          noun=s.adapter.NOUN)[1]
            else:
                error = f"FreeCAD cannot build it: {result.getStatusString() or 'invalid parameters'}"
        elif s.body_type == "sheet":
            try:
                faces = result.Shape.Faces if not result.Shape.isNull() else []
            except Exception:
                faces = []
            if not faces:
                error = "Sheet leaves nothing: the section does not make a surface"
        elif s.mode in ("unite", "subtract", "intersect"):
            check = core.result_check(s.mode, s.base_volume, _volume(result), s.base_solids,
                                      len(_solids(result)), noun=s.adapter.NOUN)
            if check and check[0] == "error":
                error = check[1]
            elif check:
                warnings.append(check[1])
        if s.notice:
            warnings.insert(0, s.notice)
        warnings += list(s.field_issues.values())
        s.error, s.warnings = error, warnings
        self._show()

    def _show(self):
        s = self.session
        if s is None:
            return
        if _alive(s.box):
            s.box.refresh(s)
        ok = self._ok_button()
        if ok is not None and _alive(ok):
            ok.setEnabled(s.error is None)
            ok.setToolTip(s.error or "")

    def _remove_box(self, s=None):
        s = s or self.session
        if s is None:
            return
        if _alive(s.box):
            s.box.setParent(None)
            s.box.deleteLater()
        for w in s.filtered:
            if _alive(w) and self.cancel_filter is not None:
                w.removeEventFilter(self.cancel_filter)
        s.box = s.anchor = None
        s.filtered = []

    # ---------------------------------------------------------- watching
    def _start_timer(self):
        if self.timer is None:
            self.timer = QtCore.QTimer()
            self.timer.setInterval(150)
            self.timer.timeout.connect(self._poll)
        self.timer.start()

    def _watch(self):
        if self.observer is None:
            self.observer = _Observer(self)
            App.addDocumentObserver(self.observer)

    def _unwatch(self):
        if self.observer is not None:
            try:
                App.removeDocumentObserver(self.observer)
            except Exception:
                pass
            self.observer = None

    def _dialog_open(self):
        s = self.session
        try:
            if not Gui.Control.activeDialog():
                return False
        except Exception:
            return False
        return s.anchor is None or _alive(s.anchor)

    def _poll(self):
        s = self.session
        if s is None:
            if self.timer is not None:
                self.timer.stop()
            return
        if s.doc is None or s.doc.Name not in App.listDocuments():
            self._end("cancelled", "the document was closed")
            return
        if s.stage == "select":
            from . import commands
            if commands.pending_feature["command"] != self._section_done:
                self._end("cancelled", "no section: the plane pick or the sketch was cancelled")
                return
            # the plane pick cancelled: no task panel and no sketch open for ten polls (the shell's own check
            # waits for its idle ticks, which a panel elsewhere can keep resetting)
            try:
                busy = bool(Gui.Control.activeDialog()) or Gui.getDocument(s.doc.Name).getInEdit() is not None
            except Exception:
                busy = False
            s.idle = 0 if busy else getattr(s, "idle", 0) + 1
            if s.idle > 10:
                commands.pending_feature["command"] = None
                self._end("cancelled", "no section: the plane pick was cancelled")
            return
        if s.stage != "parameterize" or s.swapping:
            return
        if not self._dialog_open():
            self._finish()
            return
        if not _alive(s.box):
            self._attach()
        else:
            self.validate()

    # ---------------------------------------------------------- commit / cancel
    def _finish(self, force=False):
        s = self.session
        name = s.adapter.name if not s.edit else "Edit " + s.adapter.name
        note = ""
        try:
            pending = self._own_transaction(s)
        except Exception:
            pending = False
        if pending and not s.cancelled:
            # PartDesign's OK leaves edit mode before it commits, and leaving edit mode lets the event loop run
            # (the workbench switches back), so the panel can be gone a moment before the commit. Never abort
            # here (measured: that threw away committed extrudes); wait for the commit, then report.
            s.waits = getattr(s, "waits", 0) + 1
            if s.waits < 14 and not force:
                return
            note = "the panel closed with the transaction still open; left to FreeCAD"
        f = s.feature()
        # not from the undo count: FreeCAD's undo list has a size limit, and a full one stops growing
        outcome = "cancelled" if s.cancelled or f is None else "committed"
        grew = bool(core.undo_steps_added(s.undo_names, s.doc.UndoNames))
        if outcome == "committed" and grew and s.doc.UndoNames and s.doc.UndoNames[0] != name:
            note = (note + "; " if note else "") + f"undo step is '{s.doc.UndoNames[0]}', not '{name}'"
        self._end(outcome, note)

    def _end(self, outcome, note=""):
        s = self.session
        self.session = None
        selection_filter.manager().pop_cue(self.cue_text)
        if s is not None:
            selection_filter.manager().deactivate_command(s.adapter.name)
        if self.timer is not None:
            self.timer.stop()
        self._unwatch()
        self._unlisten()
        if s is None:
            return
        self._remove_box(s)
        s.stage = outcome
        doc_open = s.doc is not None and s.doc.Name in App.listDocuments()
        f = (s.result() if hasattr(s, "result") else s.feature()) if doc_open else None
        if outcome == "committed" and f is not None:
            # The active Body stays the one the user works in: a New Body is a result, not a change of the
            # work body (making it active left no active Body once its extrude was undone, and FreeCAD then
            # refused the next sketch). The selection is left alone too: the next command may already have
            # been given one (a face picked right after OK reaches here before this command noticed).
            s.result_body = body_of(f).Name if body_of(f) is not None else None
            if s.edges is not None:
                if self._highlighted(s):
                    Gui.Selection.clearSelection()       # only the section's highlight: a next X must not reuse it
                # PartDesign's OK hides the profile; a sketch used in part stays as it was (NX), its other curves
                # are still to be picked
                vo = getattr(s.sketch, "ViewObject", None)
                if vo is not None and s.visibility.get(s.sketch.Name):
                    vo.Visibility = True
        elif outcome in ("cancelled", "failed") and doc_open:
            self._restore_visibility(s)
            if s.edges is not None and self._highlighted(s):
                Gui.Selection.clearSelection()           # only the section's highlight: a fresh pick stays
            if not Gui.Selection.getSelectionEx("", 0):       # nothing picked since: put the old selection back
                for d, o, sub in s.selection:
                    try:
                        if App.getDocument(d).getObject(o) is not None:
                            Gui.Selection.addSelection(d, o, sub)
                    except Exception:
                        pass
            try:
                if s.active_body is not None:
                    Gui.getDocument(s.doc.Name).ActiveView.setActiveObject("pdbody", s.active_body)
            except Exception:
                pass
        self._restore_gate(s)
        result = {"command": s.adapter.name, "edit": s.edit, "outcome": outcome, "mode": s.mode,
                  "document": s.doc.Name if doc_open else None, "body": s.result_body,
                  "feature": getattr(s, "result_name", s.feature_name) if f is not None else None,
                  "tool_feature": s.feature_name if f is not None else None,
                  "target": getattr(s, "target_name", None), "body_type": getattr(s, "body_type", "solid"),
                  "section": (s.sketch.Name if s.sketch is not None and doc_open else None,
                              list(s.edges) if s.edges is not None else None),
                  "undo": (s.doc.UndoNames[0] if doc_open and s.doc.UndoNames else None),
                  # from the names: a full undo list keeps its count when a step is added
                  "undo_steps": core.undo_steps_added(s.undo_names, s.doc.UndoNames) if doc_open else None,
                  "error": s.error, "warnings": list(s.warnings), "note": note}
        self.history.append(result)
        self.log(f"end {result['command']}{' edit' if s.edit else ''}: {outcome} {s.mode} {note}".rstrip())
        # FreeCAD refreshed the commands' enabled state when the panel closed, while this command still counted
        # as running: refresh again, or X and Edit Parameters stay greyed out until something else changes
        QtCore.QTimer.singleShot(0, _update_commands)
        label = ("Edit " if s.edit else "") + s.adapter.name
        _status(f"{label}: {outcome}" + (f" ({core.LABELS.get(s.mode, s.mode)})" if s.mode else "")
                + (f"; {note}" if note else ""))

    # ---------------------------------------------------------- selection scope
    @staticmethod
    def _type_filter_widget():
        try:
            from . import shell
            return getattr(shell.instance(), "type_filter", None)
        except Exception:
            return None

    def _suspend_gate(self):
        """Lift the user's Type Filter (the selection manager's global layer) while the command picks its own
        inputs; the Selection Scope stays in force. The Top Border Bar's filter is greyed out meanwhile."""
        s = self.session
        m = selection_filter.manager()
        if not m.global_kinds:
            return
        s.gate_kinds = m.global_kinds
        s.gate_kind = m.global_kind
        m.set_global(kinds=())
        tf = self._type_filter_widget()
        if tf is not None:
            tf.setEnabled(False)
            tf.setToolTip("Type Filter: off while the command picks its own inputs")
        self.log(f"Type Filter {selection_core.type_filter_label(s.gate_kinds)} lifted")

    def _restore_gate(self, s):
        if not getattr(s, "gate_kinds", ()):
            return
        tf = self._type_filter_widget()
        try:
            # the filter the Top Border Bar shows: the user's choice, which lifting it did not change
            kinds = tf.kinds() if tf is not None and hasattr(tf, "kinds") else s.gate_kinds
            if not kinds:
                kinds = s.gate_kinds
            m = selection_filter.manager()
            if m.global_kinds != kinds:
                # while FreeCAD's panel is still closing the manager waits for it, then installs the gate
                m.set_global(kinds=kinds)
            if tf is not None and hasattr(tf, "_sync"):
                tf._sync(kinds)
        except Exception as e:
            self.log(f"Type Filter not restored: {e}")
        if tf is not None:
            tf.setEnabled(True)
            tf.setToolTip("Type Filter: limit what can be selected")


CONTROLLER = Controller()


# --------------------------------------------------------------------------
# Part Navigator / graphics window MB3 menu
# --------------------------------------------------------------------------
class ContextMenu:
    """Adds Edit Parameters (through the controller, or an NX dialog) to the MB3 menu of a
    feature it can edit."""

    def modifyContextMenu(self, recipient):
        from . import direct_ui, dressup_ui, hole_ui, pattern_ui, primitive_ui, rib_ui, thread_ui
        try:
            sel = Gui.Selection.getSelection()
        except Exception:
            return []
        if len(sel) == 1 and (adapter_for(sel[0]) is not None or primitive_ui.editable(sel[0]) is not None
                              or thread_ui.editable(sel[0]) is not None or hole_ui.editable(sel[0]) is not None
                              or rib_ui.editable(sel[0]) is not None or dressup_ui.editable(sel[0]) is not None
                              or direct_ui.editable(sel[0]) is not None
                              or pattern_ui.editable(sel[0]) is not None
                              or pattern_ui.mirror_editable(sel[0]) is not None) and not CONTROLLER.busy():
            return [{"insert": "NXStyle_EditParameters", "menuItem": "Std_ToggleVisibility"}]
        return []


_menu = None


def install_context_menu():
    global _menu
    if _menu is None and hasattr(Gui, "addWorkbenchManipulator"):
        _menu = ContextMenu()
        Gui.addWorkbenchManipulator(_menu)
