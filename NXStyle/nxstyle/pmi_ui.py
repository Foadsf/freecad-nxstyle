# SPDX-License-Identifier: LGPL-2.1-or-later
"""PMI: NX's Product and Manufacturing Information, 3D annotations that belong to the model.

FreeCAD has no PMI. These are document objects (App::FeaturePython) in a PMI folder of the Part
Navigator, as in NX:

- PMI Dimension: a distance between two faces, the diameter or radius of a cylinder, the angle
  between two faces or edges, or a coordinate of a feature from an origin, measured from the model
  (it follows design changes), with deviations, Basic, and a count (4X);
- PMI Feature Control Frame: characteristic, Ø zone, tolerance, material condition, datums, and the
  frame modifiers projected zone Ⓟ, free state Ⓕ, tangent plane Ⓣ, CZ/SZ, unequally disposed
  zone (UZ) and datum translation;
- PMI Datum Feature Symbol: a letter on a face; PMI Datum Target: a point, line or area target
  (A1, A2, ...) establishing a datum, fixed or movable;
- PMI Surface Texture, Weld and Edge Condition: the ISO 1302 / ISO 2553 / ISO 13715 symbols as
  semantic objects on a face or edge;
- PMI Note: text with a leader to a face (NX's Annotation > Note);
- PMI Centerline: the axis of a cylindrical face, drawn dash-dot past its ends (NX's Supplemental Geometry >
  Centerline).

Labels lie in an annotation plane (pmi_draw.py) and are placed where the user clicks in it (and can be
dragged afterwards, or moved with PMI > Move Label); without a click they are laid out automatically round
the part (pmi_layout.py), and PMI > Arrange Labels does that again. PMI may be attached in an assembly to
component faces: the references resolve in global coordinates, so the annotation follows component
placement changes.

Each is attached to faces by a link that FreeCAD's topological naming keeps on the same face.
They are drawn in their annotation plane, as on a drawing: leaders with arrowheads, linear dimensions with
extension lines, datum triangles on the feature; feature control frames use the same drawing as NXStyle's
Drafting dialogs (gdt.py).
The semantic content (pmi.py) feeds the inspection plan, the functional gauge sizes, the ASME
checks, the tolerance stack-up (Add from PMI), Drafting's Inherit PMI and the technical data
package.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import config, gdt, iso, pmi, refs
from .qt import QtCore, QtWidgets

TYPES = ["Dimension", "Feature Control Frame", "Datum Feature", "Datum Target", "Surface Texture",
         "Weld", "Edge Condition", "Note", "Centerline"]
DIM_TYPES = ["Distance", "Diameter", "Radius", "Angle", "Coordinate"]
FRAME_MODIFIER_NAMES = ["Projected Zone", "Free State", "Tangent Plane", "Combined Zone",
                        "Separate Zones", "Unequally Disposed Zone"]
FRAME_MODIFIER_CODES = {"Projected Zone": "P", "Free State": "F", "Tangent Plane": "T",
                        "Combined Zone": "CZ", "Separate Zones": "SZ", "Unequally Disposed Zone": "UZ"}
CENTERLINE_OVERRUN = 0.08         # a centerline runs past each end of its cylinder by this share of its length
MODIFIERS = ["None", "MMC", "LMC"]
FRAME_STYLES = ["Single Frame", "Composite Frame", "Stacked Frames"]
BALLOON = 1.05            # room for a label's number balloon, in label heights


def _prop(obj, kind, name, group, doc, value=None, mode=None):
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, group, doc)
        if value is not None:
            setattr(obj, name, value)
    if mode is not None:
        obj.setEditorMode(name, mode)


# ------------------------------------------------------------------ the document object
class PMIFeature:
    def __init__(self, obj, kind):
        obj.Proxy = self
        self.setup(obj, kind)

    def setup(self, obj, kind=None):
        g = "PMI"
        _prop(obj, "App::PropertyEnumeration", "PMIType", g, "What this PMI is")
        if kind is not None:
            obj.PMIType = TYPES
            obj.PMIType = kind
        obj.setEditorMode("PMIType", 1)
        _prop(obj, "App::PropertyLinkSubList", "References", g, "The faces (or edges) it is attached to")
        _prop(obj, "App::PropertyInteger", "Number", g, "Characteristic number (balloon) in the inspection plan", 0)
        _prop(obj, "App::PropertyVector", "LabelOffset", g, "Where the label sits, from the attachment point (mm)")
        _prop(obj, "App::PropertyVector", "Anchor", g, "Attachment point on the model", mode=1)
        _prop(obj, "App::PropertyVector", "Anchor2", g, "Second attachment point (distance)", mode=2)
        _prop(obj, "App::PropertyString", "FeatureType", g, "plane, hole, pin, width or other", mode=1)
        _prop(obj, "App::PropertyString", "Callout", g, "The annotation as text", mode=1)
        _prop(obj, "App::PropertyBool", "Valid", g, "Measured from its faces at the last recompute; when false the "
              "Callout says why, and the inspection plan, drawings, analyses and exports do not use its old values",
              True, mode=1)
        _prop(obj, "App::PropertyLinkList", "Views", g, "The model views it is displayed in (empty: all views); "
              "PMI > Display in Views changes them")
        _prop(obj, "App::PropertyBool", "AutoPlaced", g, "The label is laid out automatically; placing it with the "
              "mouse switches this off, PMI > Arrange Labels on", kind is not None)     # an older part keeps its places
        _prop(obj, "App::PropertyLinkHidden", "StackedUnder", g, "The PMI of the same feature this label hangs under; "
              "they share its leader", mode=1)
        _prop(obj, "App::PropertyEnumeration", "AnnotationPlane", g,
              "The plane the label lies in while the PMI is displayed in all views or in an oblique one (Isometric); "
              "in Front, Top and the other straight model views it is the view's")
        if not obj.getEnumerationsOfProperty("AnnotationPlane"):
            obj.AnnotationPlane = ["Front", "Top", "Right", "Back", "Bottom", "Left"]
        k = obj.PMIType
        _prop(obj, "App::PropertyString", "Component", g,
              "The assembly component it is attached to, when created in an assembly context", "")
        if k in ("Dimension", "Feature Control Frame", "Datum Target", "Surface Texture", "Weld",
                 "Edge Condition"):
            _prop(obj, "App::PropertyFloat", "Uncertainty", "Inspection","Expanded measurement uncertainty U (k = 2) "
                  "of the method that checks it (mm); 0 = not stated. Gives the TUR and the ISO 14253-1 acceptance "
                  "limits in the inspection plan", 0.0)
        if k == "Dimension":
            d = "Dimension"
            _prop(obj, "App::PropertyEnumeration", "DimensionType", d, "Distance, Diameter or Radius")
            if kind is not None:
                obj.DimensionType = DIM_TYPES
            _prop(obj, "App::PropertyFloat", "Nominal", d, "Measured from the model (mm)", mode=1)
            _prop(obj, "App::PropertyFloat", "UpperDeviation", d, "Plus tolerance (mm)", 0.0)
            _prop(obj, "App::PropertyFloat", "LowerDeviation", d, "Minus tolerance, as a positive number (mm)", 0.0)
            _prop(obj, "App::PropertyString", "Fit", d, "ISO 286 tolerance class, e.g. H7 (hole) or g6 (shaft); "
                  "it gives the deviations", "")
            _prop(obj, "App::PropertyBool", "Envelope", d, "ISO 14405 envelope (E): perfect form at MMC", False)
            _prop(obj, "App::PropertyBool", "Basic", d, "Theoretically exact (boxed), no tolerance", False)
            _prop(obj, "App::PropertyInteger", "Quantity", d, "Number of like features (4X)", 1)
            _prop(obj, "App::PropertyEnumeration", "Axis", d, "Coordinate dimension: the axis it measures along")
            if kind is not None or not obj.getEnumerationsOfProperty("Axis"):
                obj.Axis = ["X", "Y", "Z"]
            _prop(obj, "App::PropertyFloat", "ShorterSide", d,
                  "Angle: length of the shorter side, for the ISO 2768 angular general tolerance", 0.0, mode=2)
            _prop(obj, "App::PropertyString", "Origin", d,
                  "Coordinate dimension: what the coordinate is measured from (a datum letter or a name); "
                  "with a second reference face, that face is the origin", "")
        elif k == "Feature Control Frame":
            f = "Feature Control Frame"
            _prop(obj, "App::PropertyEnumeration", "Characteristic", f, "Geometric characteristic")
            if kind is not None:
                obj.Characteristic = [c.title() for c in gdt.CHARACTERISTICS]
            _prop(obj, "App::PropertyFloat", "Tolerance", f, "Tolerance zone (mm)", 0.1)
            _prop(obj, "App::PropertyBool", "ZoneDiameter", f, "Ø: a cylindrical zone", False)
            _prop(obj, "App::PropertyEnumeration", "MaterialCondition", f, "Modifier on the tolerance")
            if kind is not None:
                obj.MaterialCondition = MODIFIERS
            _prop(obj, "App::PropertyStringList", "DatumReferences", f,
                  "Primary, secondary, tertiary datum, e.g. A, D(M), B")
            low = "Lower Row"
            for name, kind_, doc_ in (
                    ("FrameStyle", "App::PropertyEnumeration", "Single Frame; Composite Frame (ASME Y14.5: the lower "
                     "row refines spacing and orientation only); Stacked Frames (two single-segment frames)"),
                    ("LowerTolerance", "App::PropertyFloat", "The lower row's tolerance (mm), tighter than the upper"),
                    ("LowerMaterialCondition", "App::PropertyEnumeration", "Modifier on the lower row's tolerance"),
                    ("LowerDatumReferences", "App::PropertyStringList", "The lower row's datums (a composite frame "
                     "repeats the upper row's, in order: they orient, never locate)")):
                _prop(obj, kind_, name, low, doc_)
            if not obj.getEnumerationsOfProperty("FrameStyle"):     # new, or a part from before two-row frames
                obj.FrameStyle = FRAME_STYLES
                obj.FrameStyle = "Single Frame"
            if not obj.getEnumerationsOfProperty("LowerMaterialCondition"):
                obj.LowerMaterialCondition = MODIFIERS
                obj.LowerMaterialCondition = "None"
            _prop(obj, "App::PropertyStringList", "FrameModifiers", f,
                  "Frame modifiers: Projected Zone, Free State, Tangent Plane, Combined Zone, "
                  "Separate Zones, Unequally Disposed Zone")
            _prop(obj, "App::PropertyFloat", "ProjectedHeight", f,
                  "Projected tolerance zone Ⓟ: the projection height (mm)", 0.0)
            _prop(obj, "App::PropertyFloat", "UnequalOffset", f,
                  "Unequally disposed zone (UZ): the zone's displacement from the true profile (mm)", 0.0)
        elif k == "Datum Feature":
            _prop(obj, "App::PropertyString", "Letter", "Datum Feature", "Datum letter", "A")
        elif k == "Datum Target":
            t = "Datum Target"
            _prop(obj, "App::PropertyString", "Letter", t, "Datum letter the target establishes", "A")
            _prop(obj, "App::PropertyInteger", "TargetNumber", t, "Target number (A1, A2, ...)", 1)
            _prop(obj, "App::PropertyEnumeration", "TargetType", t, "Point, Line or Area target")
            if kind is not None or not obj.getEnumerationsOfProperty("TargetType"):
                obj.TargetType = ["Point", "Line", "Area"]
            _prop(obj, "App::PropertyEnumeration", "TargetShape", t, "Area target shape")
            if kind is not None or not obj.getEnumerationsOfProperty("TargetShape"):
                obj.TargetShape = ["Circle", "Rectangle"]
            _prop(obj, "App::PropertyFloat", "TargetSize", t,
                  "Area target: the simulator pad's diameter, or its width (mm)", 0.0)
            _prop(obj, "App::PropertyFloat", "TargetLength", t,
                  "Rectangular area target: its other side (mm)", 0.0)
            _prop(obj, "App::PropertyBool", "Movable", t,
                  "Movable datum target: the simulator adjusts to the part", False)
            _prop(obj, "App::PropertyVector", "TargetLocation", t,
                  "Where the target seats on the model (mm); zero: the attachment point")
            _prop(obj, "App::PropertyBool", "TargetLocated", t,
                  "TargetLocation is set, even at the model origin", False)
        elif k == "Surface Texture":
            t = "Surface Texture"
            _prop(obj, "App::PropertyEnumeration", "Parameter", t, "Surface parameter")
            if kind is not None or not obj.getEnumerationsOfProperty("Parameter"):
                obj.Parameter = ["Ra", "Rz"]
            _prop(obj, "App::PropertyFloat", "Value", t, "Upper limit (µm)", 1.6)
            _prop(obj, "App::PropertyFloat", "LowerValue", t, "Lower limit (µm); 0 = none", 0.0)
            _prop(obj, "App::PropertyFloat", "Cutoff", t, "Cutoff length λc (mm); 0 = default", 0.0)
            _prop(obj, "App::PropertyString", "Lay", t, "Lay symbol: =, X, M, C, R or P", "")
            _prop(obj, "App::PropertyString", "Process", t, "Manufacturing process, e.g. ground", "")
        elif k == "Weld":
            t = "Weld"
            _prop(obj, "App::PropertyEnumeration", "WeldType", t, "Weld type (ISO 2553 elementary symbol)")
            if kind is not None or not obj.getEnumerationsOfProperty("WeldType"):
                obj.WeldType = [w.title() if len(w) > 1 else w for w in pmi.WELD_TYPES]
            _prop(obj, "App::PropertyFloat", "WeldSize", t, "Leg length or groove depth (mm)", 0.0)
            _prop(obj, "App::PropertyFloat", "WeldLength", t, "Weld length (mm); 0 = all along the joint", 0.0)
            _prop(obj, "App::PropertyFloat", "WeldPitch", t, "Intermittent weld pitch (mm); 0 = continuous", 0.0)
            _prop(obj, "App::PropertyEnumeration", "Contour", t, "Weld contour")
            if kind is not None or not obj.getEnumerationsOfProperty("Contour"):
                obj.Contour = ["None", "Flush", "Convex", "Concave"]
            _prop(obj, "App::PropertyString", "Finish", t, "Contour finish: ground, machined or chipped", "")
            _prop(obj, "App::PropertyBool", "OtherSide", t, "The same weld on the other side of the joint", False)
        elif k == "Edge Condition":
            t = "Edge Condition"
            _prop(obj, "App::PropertyEnumeration", "EdgeKind", t, "External or internal edge")
            if kind is not None or not obj.getEnumerationsOfProperty("EdgeKind"):
                obj.EdgeKind = ["External", "Internal"]
            _prop(obj, "App::PropertyEnumeration", "Condition", t, "Edge condition (ISO 13715)")
            if kind is not None or not obj.getEnumerationsOfProperty("Condition"):
                obj.Condition = [c.title() for c in pmi.EDGE_CONDITIONS]
            _prop(obj, "App::PropertyFloat", "SizeMin", t, "Chamfer leg / radius, lower limit (mm)", 0.0)
            _prop(obj, "App::PropertyFloat", "SizeMax", t, "Chamfer leg / radius, upper limit (mm)", 0.0)
        elif k == "Note":
            _prop(obj, "App::PropertyStringList", "Text", "Note", "The note's lines")

    def onDocumentRestored(self, obj):
        self.setup(obj)
        view = getattr(obj, "ViewObject", None)
        if view is not None and isinstance(getattr(view, "Proxy", None), PMIView):
            view.Proxy.update(obj)              # its faces were not there yet while the file loaded

    def onChanged(self, obj, prop):
        """An offset typed in the properties is the user's choice of place, as a dragged label is."""
        if prop != "LabelOffset" or not getattr(obj, "AutoPlaced", False) or "Restore" in obj.State \
                or getattr(obj.Document, "Transacting", False):
            return
        from . import pmi_draw
        if not pmi_draw.arranging():
            obj.AutoPlaced = False
            obj.StackedUnder = None

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        """Measure from the faces and write the callout; any failure makes the PMI invalid (Valid false, the
        reason in Callout) instead of leaving the last good value looking current (measured: a diameter whose
        face became a plane kept its old nominal and callout)."""
        before = obj.Callout
        error = evaluate(obj)
        if "Valid" in obj.PropertiesList and obj.Valid != (error is None):
            obj.Valid = error is None
        if error is not None:
            obj.Callout = f"error: {error}"
        if obj.Callout != before:
            schedule_refresh(obj.Document)         # drawings that inherited it show the new callout


def evaluate(obj):
    """Measure obj from its references and set its callout; returns the reason it is not valid, or None."""
    picks = [(o, s) for o, subs in obj.References for s in (subs or [""])]
    if not picks:
        return "it is attached to nothing (its faces were removed)"
    try:
        shapes = [refs.resolve(o, s) for o, s in picks]
    except Exception as e:
        return f"its face cannot be found ({e})"
    obj.Anchor = refs.anchor(shapes[0])
    if obj.PMIType == "Datum Target" and (getattr(obj, "TargetLocated", False)
                                          or App.Vector(obj.TargetLocation).Length > 1e-9):
        obj.Anchor = App.Vector(obj.TargetLocation)
    obj.FeatureType = classify(shapes)
    if obj.PMIType == "Dimension":
        problem = measure_dimension(obj, shapes)
        if problem:
            return problem
    elif obj.PMIType == "Centerline":
        problem = measure_axis(obj, shapes[0])
        if problem:
            return problem
    try:
        obj.Callout = pmi.text(semantic(obj))
    except ValueError as e:                      # e.g. a fit class ISO 286 does not cover
        return str(e)
    return None


def valid(obj):
    return bool(getattr(obj, "Valid", True))


def require_valid(obj):
    """Raise ValueError when a PMI an analysis reads is not valid: its values are not current."""
    if obj is not None and not valid(obj):
        raise ValueError(f"{obj.Label} is not valid ({obj.Callout}): fix its references first")


def classify(shapes):
    if len(shapes) == 1:
        return refs.feature_type(shapes[0])
    kinds = {refs.feature_type(s) for s in shapes}
    if len(kinds) == 1 and kinds <= {"hole", "pin"}:      # a pattern (4X): its holes, or its pins
        return kinds.pop()
    a, b = shapes[0], shapes[1]
    if refs.surface_kind(a) == "plane" and refs.surface_kind(b) == "plane":
        na, nb = refs.plane_normal(a), refs.plane_normal(b)
        if na.dot(nb) < -1 + 1e-9:                    # opposed: a slot or a tab
            towards = na.dot(refs.anchor(b) - refs.anchor(a)) > 0
            return "width" if not towards else "slot"
    return "other"


def measure_dimension(obj, shapes):
    """Set Nominal (and Anchor2) from the shapes; returns why it cannot be measured, or None."""
    kind = obj.DimensionType
    if kind in ("Diameter", "Radius"):
        k = refs.surface_kind(shapes[0])
        if k not in ("cylinder", "circle"):
            return f"a {kind.lower()} needs a cylindrical face or a circular edge, not a {k}"
        r = shapes[0].Surface.Radius if k == "cylinder" else shapes[0].Curve.Radius
        obj.Nominal = 2 * r if kind == "Diameter" else r
        obj.Anchor2 = obj.Anchor
        return None
    if kind == "Angle":
        return measure_angle(obj, shapes)
    if kind == "Coordinate":
        return measure_coordinate(obj, shapes)
    if len(shapes) < 2:
        return "a distance needs two faces"
    a, b = shapes[0], shapes[1]
    axis = refs.default_axis(a, b)
    d = refs.signed_distance(a, b, axis)
    obj.Nominal = abs(d)
    obj.Anchor2 = obj.Anchor + axis * d
    return None


def _direction_of(shape):
    """The direction an angle is measured from: a plane's normal, a cylinder's or line's axis."""
    k = refs.surface_kind(shape)
    if k == "plane":
        return refs.plane_normal(shape)
    if k in ("cylinder", "circle"):
        return refs.cylinder_axis(shape)[1]
    if k == "line":
        return App.Vector(shape.Curve.Direction).normalize()
    return None


def measure_angle(obj, shapes):
    """The angle between two faces or edges (degrees, 0..90 between planes/axes), following the model."""
    import math
    if len(shapes) < 2:
        return "an angle needs two faces or edges"
    da, db = _direction_of(shapes[0]), _direction_of(shapes[1])
    if da is None or db is None:
        bad = shapes[0] if da is None else shapes[1]
        return f"an angle needs planar or cylindrical faces or straight edges, not a {refs.surface_kind(bad)}"
    between = math.degrees(math.acos(min(1.0, abs(da.dot(db)))))
    flat = [refs.surface_kind(sh) == "plane" for sh in shapes[:2]]
    # a plane is given by its normal, an axis or a line lies along itself: the angle between the two kinds is the rest to 90
    obj.Nominal = 90.0 - between if flat[0] != flat[1] else between
    obj.Anchor2 = refs.anchor(shapes[1])
    sides = [sh.BoundBox.DiagonalLength for sh in shapes[:2]]
    obj.ShorterSide = min(sides) if sides else 0.0
    return None


def measure_coordinate(obj, shapes):
    """The signed coordinate of the feature along its axis, from the origin face (the second
    reference) or from the model origin; it follows the model, component moves included."""
    axis = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0), "Z": App.Vector(0, 0, 1)}[obj.Axis or "X"]
    try:
        here = refs.locate(shapes[0], axis)
        origin = refs.locate(shapes[1], axis) if len(shapes) > 1 else 0.0
    except ValueError as e:
        return f"a coordinate along {obj.Axis or 'X'}: {e}"
    obj.Nominal = here - origin
    obj.Anchor2 = obj.Anchor - axis * obj.Nominal
    return None


def measure_axis(obj, shape):
    """Anchor and Anchor2: the ends of a cylinder's axis, run past the cylinder's ends as a drafter draws a
    centerline; returns why it cannot be drawn, or None."""
    k = refs.surface_kind(shape)
    if k not in ("cylinder", "circle"):
        return f"a centerline needs a cylindrical face or a circular edge, not a {k}"
    c, d = refs.cylinder_axis(shape)
    ts = [(v.Point - c).dot(d) for v in shape.Vertexes] or [0.0]
    lo, hi = min(ts), max(ts)
    over = max((hi - lo) * CENTERLINE_OVERRUN, 2 * (shape.Surface.Radius if k == "cylinder" else shape.Curve.Radius)
               * CENTERLINE_OVERRUN)
    obj.Anchor, obj.Anchor2 = c + d * (lo - over), c + d * (hi + over)
    return None


def feature_key(obj):
    picks = [(o, s) for o, subs in obj.References for s in (subs or [""])]
    return " | ".join(refs.describe(o, s) for o, s in picks)


def semantic(obj):
    """The PMI as a pmi.py annotation dict."""
    ft = obj.FeatureType or "other"
    a = {"id": obj.Name, "label": obj.Label, "feature": feature_key(obj),
         "feature_type": "width" if ft == "slot" else ft, "number": obj.Number}
    if ft == "slot":
        a["internal"] = True
    elif ft == "width":
        a["internal"] = False
    k = obj.PMIType
    if k == "Dimension":
        a.update(kind="dimension", dim_type=obj.DimensionType.lower(), nominal=float(obj.Nominal),
                 plus=0.0 if obj.Basic else float(obj.UpperDeviation),
                 minus=0.0 if obj.Basic else float(obj.LowerDeviation), basic=bool(obj.Basic),
                 count=max(1, int(obj.Quantity)), fit=(getattr(obj, "Fit", "") or "").strip(),
                 envelope=bool(getattr(obj, "Envelope", False)))
        if obj.DimensionType == "Coordinate":
            a.update(axis=getattr(obj, "Axis", "X") or "X", origin=(getattr(obj, "Origin", "") or "").strip())
        if obj.DimensionType == "Angle":
            a["shorter_side"] = float(getattr(obj, "ShorterSide", 0.0) or 0.0) or None
    elif k == "Feature Control Frame":
        mod = {"None": ""}.get(obj.MaterialCondition, obj.MaterialCondition)
        a.update(kind="fcf", characteristic=obj.Characteristic.lower(), tolerance=float(obj.Tolerance),
                 diameter=bool(obj.ZoneDiameter), modifier=mod, datums=[parse_datum(d) for d in obj.DatumReferences
                                                                       if d.strip()])
        mods = [FRAME_MODIFIER_CODES[m] for m in (getattr(obj, "FrameModifiers", []) or [])
                if m in FRAME_MODIFIER_CODES]
        if mods:
            a["modifiers"] = mods
            a["projected_height"] = float(getattr(obj, "ProjectedHeight", 0.0) or 0.0)
            a["unequal_offset"] = float(getattr(obj, "UnequalOffset", 0.0) or 0.0)
        style = getattr(obj, "FrameStyle", "Single Frame")
        if style != "Single Frame":
            # even a zero lower tolerance: the frame style says there is a lower row, and
            # pmi.check reports the zero instead of the frame silently becoming single-row
            lm = {"None": ""}.get(obj.LowerMaterialCondition, obj.LowerMaterialCondition)
            a["frame"] = "composite" if style == "Composite Frame" else "single"
            a["lower"] = {"tolerance": float(obj.LowerTolerance), "modifier": lm,
                          "datums": [parse_datum(d) for d in obj.LowerDatumReferences if d.strip()]}
    elif k == "Datum Target":
        loc = App.Vector(obj.TargetLocation) if App.Vector(obj.TargetLocation).Length > 1e-9 else App.Vector(obj.Anchor)
        a.update(kind="datum_target", letter=(obj.Letter or "").strip().upper(),
                 target=max(1, int(obj.TargetNumber)), target_type=obj.TargetType.lower(),
                 target_shape=obj.TargetShape.lower(), size=float(obj.TargetSize),
                 length=float(obj.TargetLength), movable=bool(obj.Movable),
                 location=(loc.x, loc.y, loc.z))
    elif k == "Surface Texture":
        a.update(kind="surface_texture", parameter=obj.Parameter, value=float(obj.Value),
                 lower=float(obj.LowerValue), cutoff=float(obj.Cutoff), lay=(obj.Lay or "").strip(),
                 process=(obj.Process or "").strip())
    elif k == "Weld":
        a.update(kind="weld", weld_type=obj.WeldType.lower() if len(obj.WeldType) > 1 else obj.WeldType,
                 size=float(obj.WeldSize), length=float(obj.WeldLength), pitch=float(obj.WeldPitch),
                 contour="" if obj.Contour == "None" else obj.Contour.lower(),
                 finish=(obj.Finish or "").strip(), other_side=bool(obj.OtherSide))
    elif k == "Edge Condition":
        a.update(kind="edge_condition", edge=obj.EdgeKind.lower(), condition=obj.Condition.lower(),
                 size_min=float(obj.SizeMin), size_max=float(obj.SizeMax))
    elif k == "Note":
        a.update(kind="note", text="\n".join(obj.Text))
    elif k == "Centerline":
        s, e = tuple(obj.Anchor), tuple(obj.Anchor2)
        # the ends are in the callout, so a drawing that inherited it is redrawn when the axis moves
        a.update(kind="centerline", start=s, end=e, text="centerline ({:.3f}, {:.3f}, {:.3f}) to ({:.3f}, {:.3f}, "
                 "{:.3f})".format(*s, *e))
    else:
        a.update(kind="datum", letter=(obj.Letter or "").strip().upper())
    component = (getattr(obj, "Component", "") or "").strip()
    if component:
        a["component"] = component
    views = [v.Label for v in getattr(obj, "Views", []) or []]
    if views:
        a["views"] = views
    u = float(getattr(obj, "Uncertainty", 0.0) or 0.0)
    if u > 0:
        a["uncertainty"] = u
    if not valid(obj):
        a["valid"] = False
        a["invalid"] = (obj.Callout or "").replace("error: ", "", 1)
    return a


def parse_datum(text):
    """'B(M)' -> [B, MMC]; 'B(M)(T)' -> [B, MMC, T] (datum translation); 'B(T)' -> [B, '', T]."""
    t = text.strip().upper().replace(" ", "")
    translation = []
    if t.endswith("(T)"):
        translation, t = ["T"], t[:-3]
    for tag, mod in (("(M)", "MMC"), ("(L)", "LMC"), ("MMC", "MMC"), ("LMC", "LMC"), ("MMB", "MMC"), ("LMB", "LMC")):
        if t.endswith(tag):
            return [t[: -len(tag)], mod] + translation
    return [t, ""] + translation


def folder(doc):
    """The Part Navigator's PMI folder; it also holds the part's tolerancing standard and general
    tolerance note (what the title block of a drawing says)."""
    g = doc.getObject("PMI")
    if g is None or not g.isDerivedFrom("App::DocumentObjectGroup"):
        g = doc.addObject("App::DocumentObjectGroup", "PMI")
        g.Label = "PMI"
    if "Standard" not in g.PropertiesList:
        g.addProperty("App::PropertyEnumeration", "Standard", "Tolerancing",
                      "ISO GPS (ISO 8015 independency, ISO 2768) or ASME Y14.5 (Rule #1)")
        g.Standard = ["ISO GPS", "ASME Y14.5"]
        g.Standard = "ISO GPS"
    if "GeneralTolerance" not in g.PropertiesList:
        g.addProperty("App::PropertyString", "GeneralTolerance", "Tolerancing",
                      "General tolerances for dimensions without their own, e.g. ISO 2768-mK (add -E for the "
                      "envelope on every feature of size)")
    if "LabelHeight" not in g.PropertiesList:
        g.addProperty("App::PropertyFloat", "LabelHeight", "Labels",
                      "Height of a one-row PMI label on the model (mm); 0: from the model's size. PMI > Arrange "
                      "Labels lays the labels out again after a change")
    views_group(doc)
    return g


# ------------------------------------------------------------------ model views
VIEWS_GROUP = "ModelViews"


class ModelViewFeature:
    """An NX model view: a viewing direction and screen up. The part's work view is the Model Views
    folder's WorkView; new PMI goes into it."""

    def __init__(self, obj):
        obj.Proxy = self
        self.setup(obj)

    def setup(self, obj):
        g = "Model View"
        _prop(obj, "App::PropertyVector", "Direction", g, "Viewing direction, from the eye into the model")
        _prop(obj, "App::PropertyVector", "Up", g, "What is up on the screen")

    def onDocumentRestored(self, obj):
        self.setup(obj)

    def execute(self, obj):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None


class ModelViewView:
    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        self.vobj = vobj

    def getIcon(self):
        return config.resource("icons", "model_view.svg")

    def doubleClicked(self, vobj):
        activate(vobj.Object)
        return True

    def dumps(self):
        return None

    def loads(self, state):
        return None


def views_group(doc, make=True):
    """The Part Navigator's Model Views folder, with NX's eight standard views when it is made."""
    g = doc.getObject(VIEWS_GROUP)
    if g is not None and g.isDerivedFrom("App::DocumentObjectGroup"):
        return g
    if not make:
        return None
    from . import pmi_views
    g = doc.addObject("App::DocumentObjectGroup", VIEWS_GROUP)
    g.Label = "Model Views"
    g.addProperty("App::PropertyLink", "WorkView", "Model Views",
                  "The work view: new PMI goes into it, PMI not displayed in it are hidden (none: all show)")
    for name in pmi_views.ORDER:
        make_view(doc, name, *pmi_views.STANDARD[name], group=g)
    return g


def make_view(doc, label, direction, up, group=None):
    v = doc.addObject("App::FeaturePython", "ModelView")
    ModelViewFeature(v)
    v.Label = label
    v.Direction = App.Vector(*direction)
    v.Up = App.Vector(*up)
    if App.GuiUp:
        ModelViewView(v.ViewObject)
    (group or views_group(doc)).addObject(v)
    return v


def model_views(doc):
    g = views_group(doc, make=False)
    return [o for o in g.Group if isinstance(getattr(o, "Proxy", None), ModelViewFeature)] if g else []


def work_view(doc):
    g = views_group(doc, make=False)
    return getattr(g, "WorkView", None) if g is not None else None


def view_of(obj):
    """(direction, up) of the plane a PMI's label lies in: its first model view's when that looks straight at the
    model, else (Isometric, a view the user turned, all views) its own annotation plane's: a length can only be
    dimensioned in a plane it lies in."""
    from . import pmi_views
    views = getattr(obj, "Views", None) or []
    if views and pmi_views.square(tuple(views[0].Direction)):
        v = views[0]
        return tuple(v.Direction), tuple(v.Up)
    return pmi_views.STANDARD.get(str(getattr(obj, "AnnotationPlane", "Front")), pmi_views.STANDARD["Front"])


def apply_visibility(doc):
    """Show the PMI displayed in the work view (all of them when there is none), as NX does."""
    from . import pmi_views
    w = work_view(doc)
    shown = []
    for p in all_pmi(doc):
        show = pmi_views.shown([v.Name for v in getattr(p, "Views", []) or []], w.Name if w else None)
        if App.GuiUp and p.ViewObject is not None and p.ViewObject.Visibility != show:
            p.ViewObject.Visibility = show
        if show:
            shown.append(p.Name)
    return shown


def activate(view):
    """Make view the work view: the camera turns to it, and only its PMI show."""
    from . import pmi_views
    doc = view.Document
    g = views_group(doc)
    g.WorkView = view
    for v in model_views(doc):
        v.Label2 = "Work" if v is view else ""
    shown = apply_visibility(doc)
    if App.GuiUp:
        gd = Gui.getDocument(doc.Name)
        av = gd.ActiveView if gd is not None else None
        if av is not None and hasattr(av, "setCameraOrientation"):
            if hasattr(av, "stopAnimating"):
                av.stopAnimating()        # a view turn still running (Home, F8) would turn the camera back
            av.setCameraOrientation(pmi_views.quaternion(tuple(view.Direction), tuple(view.Up)))
            av.fitAll()
    last_view.update(work=view.Label, shown=shown)
    return shown


def show_all(doc):
    g = views_group(doc, make=False)
    if g is not None:
        g.WorkView = None
        for v in model_views(doc):
            v.Label2 = ""
    return apply_visibility(doc)


def arrange_labels(doc, objs=None):
    """PMI > Arrange Labels: lay out the automatic labels again, and objs (or, with none given, every label) with
    them. Returns the names of the PMI laid out."""
    from . import pmi_draw
    return pmi_draw.arrange(doc, all_pmi(doc) if objs is None else objs)


last_view = {}


def settings(doc):
    """(standard 'ISO' or 'ASME', general tolerance note or None) of a part."""
    g = doc.getObject("PMI")
    if g is None or "Standard" not in g.PropertiesList:
        return "ISO", None
    return ("ASME" if str(g.Standard).startswith("ASME") else "ISO"), (g.GeneralTolerance.strip() or None)


def all_pmi(doc):
    return [o for o in doc.Objects if isinstance(getattr(o, "Proxy", None), PMIFeature)]


def create(kind, picks, doc=None, place_at=None, **values):
    """Create a PMI of kind attached to picks [(object, subname), ...]. place_at: a model point the
    label is placed at (the user's click, projected into its annotation plane); without it the label is laid
    out automatically, and the other automatic labels make room for it."""
    doc = doc or App.ActiveDocument
    name = {"Dimension": "PMI_Dimension", "Feature Control Frame": "PMI_FCF", "Datum Feature": "PMI_Datum",
            "Datum Target": "PMI_DatumTarget", "Surface Texture": "PMI_SurfaceTexture", "Weld": "PMI_Weld",
            "Edge Condition": "PMI_EdgeCondition", "Note": "PMI_Note", "Centerline": "PMI_Centerline"}[kind]
    obj = doc.addObject("App::FeaturePython", name)
    PMIFeature(obj, kind)
    obj.References = list(picks)
    for k, v in values.items():
        setattr(obj, k, v)
    if not (getattr(obj, "Component", "") or "").strip():
        obj.Component = component_of(picks)
    assembly = next((top for o, _ in picks for top, _path in (getattr(o, "Parents", None) or [])
                     if top.isDerivedFrom("Assembly::AssemblyObject")), None)
    if assembly is not None:
        folder(doc)                       # settings live in the PMI folder; the PMI itself in the assembly
        assembly.addObject(obj)
    else:
        folder(doc).addObject(obj)
    w = work_view(doc)
    if w is not None and "Views" not in values:
        obj.Views = [w]                   # NX: a new PMI goes into the work view
    if App.GuiUp:
        PMIView(obj.ViewObject)
    doc.recompute()
    if kind != "Centerline":              # a centerline has no label
        from . import pmi_draw
        if place_at is not None:
            place_label(obj, place_at)
        elif obj.LabelOffset.Length > 1e-9:
            obj.AutoPlaced = False            # values gave it a place
        pmi_draw.arrange(doc)
    obj.Label = default_label(obj)
    return obj


def component_of(picks):
    """The assembly component the picks belong to (its label), or "": a pick on a component link,
    or through a container path (Assembly.Link.Face1), is assembly PMI."""
    for o, sub in picks:
        if o.isDerivedFrom("App::Link") or o.isDerivedFrom("Assembly::AssemblyObject"):
            leaf = (sub or "").split(".")[0]
            comp = o.Document.getObject(leaf) if leaf else None
            return comp.Label if comp is not None else o.Label
        try:
            parents = o.Parents
        except Exception:
            parents = []
        for top, path in parents or []:
            if top.isDerivedFrom("Assembly::AssemblyObject"):
                return o.Label
    return ""


def place_label(obj, point):
    """Put obj's label at the model point (a click), in its annotation plane. It is no longer placed automatically;
    the labels that hang under it come along."""
    from . import pmi_draw, pmi_views
    before = App.Vector(obj.Anchor) + App.Vector(obj.LabelOffset)
    offset = pmi_views.offset_for_click(tuple(obj.Anchor), tuple(point), *view_of(obj))
    obj.LabelOffset = App.Vector(*offset)
    pmi_draw.moved_by_user(obj, before)
    return obj.LabelOffset


def default_label(obj):
    k = obj.PMIType
    if k == "Datum Feature":
        return f"Datum {obj.Letter}"
    if k in ("Datum Target", "Surface Texture", "Weld", "Edge Condition"):
        return obj.Callout[:40] if obj.Callout and not obj.Callout.startswith("error") else k
    if k == "Note":
        return f"Note {(obj.Text or [''])[0][:24]}".strip()
    if k == "Centerline":
        return "Centerline"
    if k == "Feature Control Frame":
        return obj.Characteristic
    return f"{obj.DimensionType} {obj.Nominal:.3f}"


def solids(doc):
    """The shapes of the document's parts (a body once, not each of its features)."""
    out = []
    for o in doc.Objects:
        if o.isDerivedFrom("PartDesign::Feature") and not o.isDerivedFrom("PartDesign::Body"):
            continue                            # a body's features lie inside the body's box
        try:
            s = o.Shape
            if not s.isNull() and s.Solids:
                out.append(s)
        except Exception:
            continue
    return out


def solids_box(doc):
    """The box all of the document's solids fill, or None."""
    bb = None
    for s in solids(doc):
        bb = s.BoundBox if bb is None else bb.united(s.BoundBox)
    return bb


def model_box(obj):
    """The box all of the document's solids fill, so the labels keep clear of every part, whichever they are on
    (a pin on the bench, a hole in the module); the referenced objects' box when the document has no solid."""
    bb = solids_box(obj.Document)
    if bb is not None:
        return bb
    for o, _ in obj.References:
        try:
            b = o.Shape.BoundBox
        except Exception:
            continue
        bb = b if bb is None else bb.united(b)
    return bb


def _corners(bb):
    return [(x, y, z) for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]


# ------------------------------------------------------------------ the labels
def label_svg(obj):
    """(svg, width mm, height mm) of the label drawn in the graphics window."""
    a = semantic(obj)
    if a["kind"] == "fcf":
        extra = {"modifiers": pmi.frame_modifiers(a),
                 "projected_height": f"{a.get('projected_height', 0):g}" if a.get("projected_height") else "",
                 "unequal_offset": f"{a.get('unequal_offset', 0):g}" if a.get("unequal_offset") else ""}
        low = pmi.lower(a)
        if low:
            rows = [(f"{a['tolerance']:g}", a["diameter"], a["modifier"], [tuple(d) for d in a["datums"]], extra),
                    (f"{low['tolerance']:g}", a["diameter"], low.get("modifier", ""),
                     [tuple(d) for d in low["datums"]])]
            return gdt.stacked_frame(a["characteristic"], rows, pmi.composite(a))
        svg, w = gdt.feature_control_frame(a["characteristic"], f"{a['tolerance']:g}", a["diameter"], a["modifier"],
                                           [tuple(d) for d in a["datums"]], **extra)
        return svg, w, gdt.H
    if a["kind"] == "datum":
        svg, (w, h) = gdt.datum_feature_symbol(a["letter"] or "?", "bottom")
        return svg, w, h
    if a["kind"] == "datum_target":
        size = ""
        if a["target_type"] == "area":
            size = f"Ø{a['size']:g}" if a["target_shape"] == "circle" else \
                f"{a['size']:g}x{a['length'] or a['size']:g}"
        svg, (w, h) = gdt.datum_target_symbol(a["letter"] or "?", a["target"], a["target_type"], size,
                                              a["movable"])
        return svg, w, h
    if a["kind"] == "surface_texture":
        svg, (w, h) = gdt.surface_texture_symbol(f"{a['value']:g}", a["parameter"], a["lay"], a["process"],
                                                 f"{a['cutoff']:g}" if a["cutoff"] else "")
        return svg, w, h
    if a["kind"] == "weld":
        svg, (w, h) = gdt.weld_symbol(a["weld_type"], f"{a['size']:g}" if a["size"] else "",
                                      f"{a['length']:g}" if a["length"] else "",
                                      f"{a['pitch']:g}" if a["pitch"] else "", a["contour"], a["other_side"])
        return svg, w, h
    if a["kind"] == "edge_condition":
        size = ""
        if a["size_max"]:
            size = f"{a['size_min']:g}-{a['size_max']:g}" if a["size_min"] and a["size_min"] != a["size_max"] \
                else f"{a['size_max']:g}"
        svg, (w, h) = gdt.edge_symbol(a["edge"], a["condition"], size)
        return svg, w, h
    if a["kind"] in ("note", "centerline"):
        from xml.sax.saxutils import escape
        lines = a.get("text", "").split("\n") or [""]
        w = max(gdt.text_width(t) for t in lines) + 3.0
        h = gdt.H * len(lines)
        body = f'<rect x="0" y="0" width="{w:.3f}" height="{h:.3f}" fill="white" fill-opacity="0.85" stroke="none"/>'
        for i, t in enumerate(lines):
            body += (f'<text x="1.5" y="{gdt.H * i + gdt.H / 2 + gdt.TEXT / 2 - 0.3:.3f}" font-family="{gdt.FONT}" '
                     f'font-size="{gdt.TEXT}">{escape(t)}</text>')
        return gdt._svg(w, h, body), w, h
    text = pmi.dimension_text(a)
    if a.get("basic"):
        text = text.replace("[", "").replace("]", "")
    w = gdt.text_width(text) + 3.0
    h = gdt.H
    frame = (f'<rect x="0.2" y="0.2" width="{w - 0.4:.3f}" height="{h - 0.4:.3f}" fill="white" stroke="black" '
             f'stroke-width="0.35"/>' if a.get("basic") else
             f'<rect x="0" y="0" width="{w:.3f}" height="{h:.3f}" fill="white" fill-opacity="0.85" stroke="none"/>')
    from xml.sax.saxutils import escape
    body = frame + (f'<text x="{w / 2:.3f}" y="{h / 2 + gdt.TEXT / 2 - 0.3:.3f}" font-family="{gdt.FONT}" '
                    f'font-size="{gdt.TEXT}" text-anchor="middle">{escape(text)}</text>')
    return gdt._svg(w, h, body), w, h


def label_text(obj, a=None):
    """The lines of a label that is text (a dimension, a note, an error), or None for a drawn symbol."""
    a = a or semantic(obj)
    if not pmi.is_valid(a):                        # say what is wrong, never the last good value
        return [obj.Callout or "error"]
    if a["kind"] == "dimension":
        return [pmi.dimension_text(a).replace("[", "").replace("]", "")]
    if a["kind"] == "note":
        return a.get("text", "").split("\n")
    return None


def symbol_svg(obj):
    """label_svg for the graphics window: there a datum symbol's stem and triangle are lines in the model."""
    a = semantic(obj)
    if a["kind"] != "datum":
        return label_svg(obj)
    w = max(gdt.CELL, gdt.text_width(a["letter"] or "?") + 2.0)
    return gdt.datum_box(a["letter"] or "?", w), w, gdt.H


def label_units(obj):
    """(width, height) of a label as it is drawn in the graphics window, in units a row is gdt.H high in; the
    number balloon included."""
    lines = label_text(obj)
    if lines is None:
        _, w, h = symbol_svg(obj)
    else:
        from . import pmi_label
        w, h = max(pmi_label.text_width(t) for t in lines) + 2.4, gdt.H * len(lines)
    return w + (gdt.H * BALLOON if obj.Number else 0.0), h


EDGE_ON = 0.05            # sine of the angle, about 3 degrees, below which an annotation plane is seen edge-on


def label_elements(obj, balloon="left"):
    """What a label is drawn with (see pmi_label.py and svg_shapes.py), its number in a balloon on one side."""
    from . import pmi_label, svg_shapes
    a = semantic(obj)
    lines = label_text(obj, a)
    w, h = label_units(obj)
    room = gdt.H * BALLOON if obj.Number else 0.0
    if lines is None:
        parts = svg_shapes.shapes(symbol_svg(obj)[0])
    else:
        bad = not pmi.is_valid(a)
        parts = pmi_label.text_elements(lines, w - room, "#c62828" if bad else "black" if a.get("basic") else None,
                                        "#c62828" if bad else "black" if a.get("basic") else "ink")
    if not obj.Number:
        return parts
    left = balloon == "left"
    return pmi_label.shifted(parts, room if left else 0.0) + pmi_label.balloon(obj.Number, 0.0 if left else w - room + 0.2, h)


def edge_on_switch(normal):
    """A node that empties the inheriting switches after it while the annotation plane is seen edge-on: there a label is
    a line without meaning, often across the labels of the plane that faces the viewer. Drawing and picking only; the
    label still counts for Fit."""
    from pivy import coin
    normal = coin.SbVec3f(normal.x, normal.y, normal.z)

    def look(_data, action):
        state = action.getState()
        show = -3                                         # SO_SWITCH_ALL
        if action.isOfType(coin.SoGLRenderAction.getClassTypeId()) or \
                action.isOfType(coin.SoRayPickAction.getClassTypeId()):
            coin.SoCacheElement.invalidate(state)         # another view direction, another answer
            if abs(coin.SoViewVolumeElement.get(state).getProjectionDirection().dot(normal)) < EDGE_ON:
                show = -1                                 # SO_SWITCH_NONE
        coin.SoSwitchElement.set(state, show)
    node = coin.SoCallback()
    node.setCallback(look)
    return node


class PMIView:
    """A PMI in its annotation plane: its lines and arrowheads, and the label, which can be read from both sides."""

    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        from pivy import coin
        self.vobj = vobj
        self.root = coin.SoSeparator()
        self.geo = coin.SoSeparator()
        self.root.addChild(self.geo)
        vobj.addDisplayMode(self.root, "PMI")
        self.update(vobj.Object)

    def getDisplayModes(self, vobj):
        return ["PMI"]

    def getDefaultDisplayMode(self):
        return "PMI"

    def setDisplayMode(self, mode):
        return mode

    def getIcon(self):
        obj = getattr(getattr(self, "vobj", None), "Object", None)
        k = getattr(obj, "PMIType", "")
        name = {"Feature Control Frame": "feature_control_frame", "Datum Feature": "datum_feature_symbol",
                "Datum Target": "datum_target", "Surface Texture": "surface_texture", "Weld": "weld",
                "Edge Condition": "edge_condition",
                "Note": "pmi_note", "Centerline": "pmi_centerline"}.get(k, "pmi_dimension")
        return config.resource("icons", f"{name}.svg")

    def updateData(self, obj, prop):
        if prop in ("Callout", "Anchor", "Anchor2", "LabelOffset", "Number", "StackedUnder", "AnnotationPlane",
                    "Views"):
            self.update(obj)

    def onChanged(self, vobj, prop):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def update(self, obj):
        from pivy import coin
        try:
            self.geo.removeAllChildren()
        except Exception:
            return
        if "Anchor" not in obj.PropertiesList:
            return
        if obj.PMIType == "Centerline":
            self.centerline(obj)
            return
        if "Restore" in obj.State or "AnnotationPlane" not in obj.PropertiesList:
            return                                    # onDocumentRestored draws it, when its faces are there
        from . import pmi_draw, pmi_label
        try:
            s = pmi_draw.scene(obj)
        except Exception as e:
            App.Console.PrintLog(f"NXStyle PMI: {obj.Label} cannot be drawn ({e})\n")
            return
        if s is None:
            return
        ink = coin.SoSeparator()
        flat = coin.SoLightModel()
        flat.model = coin.SoLightModel.BASE_COLOR
        col = coin.SoBaseColor()
        col.rgb = pmi_label.ink()
        style = coin.SoDrawStyle()
        style.lineWidth = 1.5
        ink += [flat, col, style]
        pts = [p for line in s["lines"] for p in line]
        if pts:
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(pts), [(p.x, p.y, p.z) for p in pts])
            ls = coin.SoLineSet()
            ls.numVertices.setValues(0, len(s["lines"]), [len(line) for line in s["lines"]])
            ink += [coords, ls]
        if s["fills"]:
            corners = [(p.x, p.y, p.z) for tri in s["fills"] for p in tri]
            fc = coin.SoCoordinate3()
            fc.point.setValues(0, len(corners), corners)
            fs = coin.SoFaceSet()
            fs.numVertices.setValues(0, len(s["fills"]), [3] * len(s["fills"]))
            ink += [fc, fs]
        if s["dot"] is not None:
            mk = coin.SoMarkerSet()
            mk.markerIndex = coin.SoMarkerSet.CIRCLE_FILLED_5_5
            mc = coin.SoCoordinate3()
            mc.point.setValues(0, 1, [(s["dot"].x, s["dot"].y, s["dot"].z)])
            ink += [mc, mk]
        flat_on = coin.SoSwitch()                         # nothing to read when the plane is seen edge-on
        flat_on.whichChild = coin.SO_SWITCH_INHERIT
        flat_on.addChild(ink)
        flat_on.addChild(self.label_node(obj, s))
        self.geo.addChild(edge_on_switch(s["plane"].n))
        self.geo.addChild(flat_on)

    @staticmethod
    def label_node(obj, s):
        """The label's lettering, frames and symbols in the annotation plane."""
        from . import pmi_label
        plane, (w, h) = s["plane"], label_units(obj)
        parts = label_elements(obj, "right" if s["side"] == "right" else "left")
        return pmi_label.node(parts, w, h, plane.r, plane.u, plane.n, s["label"], s["size"][1] / h)

    def centerline(self, obj):
        """The axis as a long dash, short dash line (ISO 128-2 type 04) between Anchor and Anchor2."""
        from pivy import coin
        a, b = App.Vector(obj.Anchor), App.Vector(obj.Anchor2)
        if (b - a).Length < 1e-9:
            return
        col = coin.SoBaseColor()
        col.rgb = (0.05, 0.05, 0.05)
        style = coin.SoDrawStyle()
        style.lineWidth = 1.2
        style.linePattern = 0xFF18                      # long dash, gap, short dash, gap
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, 2, [(a.x, a.y, a.z), (b.x, b.y, b.z)])
        ls = coin.SoLineSet()
        ls.numVertices.setValue(2)
        self.geo += [col, style, coords, ls]


# ------------------------------------------------------------------ dialogs
class _Panel:
    title = ""
    kind = ""

    def __init__(self):
        self.picks = refs.selection_refs()
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(self.title)
        self.layout = QtWidgets.QFormLayout(self.form)
        self.where = QtWidgets.QLabel()
        self.where.setWordWrap(True)
        self.where.setObjectName("pmiAttachment")
        self.layout.addRow(self.where)
        self.place_at_click = QtWidgets.QCheckBox("Place at click (then drag to move; Esc keeps the automatic place)")
        self.place_at_click.setObjectName("placeAtClick")
        self.place_at_click.setChecked(True)
        self.layout.addRow(self.place_at_click)
        self.describe()

    def describe(self):
        if self.picks:
            self.where.setText("Attached to " + ", ".join(refs.describe(o, s) for o, s in self.picks))
        else:
            self.where.setText("Select the face(s) first, then start the command.")

    def reject(self):
        Gui.Control.closeDialog()
        return True

    def uncertainty_row(self):
        """The inspection method's expanded uncertainty U: the plan then gives the TUR and the ISO 14253-1
        acceptance limits (0 = not stated)."""
        self.uncertainty = QtWidgets.QDoubleSpinBox()
        self.uncertainty.setObjectName("uncertainty")
        self.uncertainty.setRange(0.0, 10.0)
        self.uncertainty.setDecimals(4)
        self.uncertainty.setSingleStep(0.001)
        self.uncertainty.setSuffix(" mm")
        self.uncertainty.setToolTip(self.uncertainty_row.__doc__)
        self.layout.addRow("Measurement uncertainty U", self.uncertainty)

    def accept(self):
        if not self.picks:
            QtWidgets.QMessageBox.information(self.form, self.title, "Select the face(s) the PMI belongs to first.")
            return False
        doc = App.ActiveDocument
        doc.openTransaction(self.title)
        values = self.values()
        if getattr(self, "uncertainty", None) is not None:
            values["Uncertainty"] = self.uncertainty.value()
        obj = create(self.kind, self.picks, doc, **values)
        doc.recompute()
        doc.commitTransaction()
        Gui.Control.closeDialog()
        Gui.Selection.clearSelection()
        if self.place_at_click.isChecked() and self.kind != "Centerline":
            start_placement(obj)
        if obj.Callout.startswith("error"):
            App.Console.PrintError(f"{self.title}: {obj.Callout}\n")
        return True


class DimensionPanel(_Panel):
    title = "PMI Rapid Dimension"
    kind = "Dimension"
    methods = DIM_TYPES              # Rapid infers the method from the picks; Linear and Radial have fewer

    def __init__(self):
        super().__init__()
        self.type = QtWidgets.QComboBox()
        self.type.setObjectName("dimensionType")
        self.type.addItems(self.methods)
        shapes = []
        try:
            shapes = [refs.resolve(o, s) for o, s in self.picks]
        except Exception:
            pass
        if len(shapes) == 1 and refs.surface_kind(shapes[0]) in ("cylinder", "circle") and "Diameter" in self.methods:
            self.type.setCurrentIndex(self.methods.index("Diameter"))
        elif len(shapes) == 2 and "Angle" in self.methods:
            kinds = [refs.surface_kind(sh) for sh in shapes]
            if "plane" in kinds and not all(k == "plane" for k in kinds):
                self.type.setCurrentIndex(self.methods.index("Angle"))
        self.nominal = QtWidgets.QLabel(self.measure(shapes))
        self.nominal.setObjectName("nominal")
        self.fit = QtWidgets.QLineEdit()
        self.fit.setObjectName("fit")
        self.fit.setPlaceholderText("e.g. H7 or g6 (ISO 286)")
        self.limits = QtWidgets.QLabel()
        self.limits.setObjectName("fitLimits")
        self.upper = self._spin("upperDeviation")
        self.lower = self._spin("lowerDeviation")
        self.envelope = QtWidgets.QCheckBox("Envelope Ⓔ (ISO 14405)")
        self.envelope.setObjectName("envelope")
        self.basic = QtWidgets.QCheckBox("Theoretically exact (basic)")
        self.basic.setObjectName("basic")
        self.count = QtWidgets.QSpinBox()
        self.count.setObjectName("quantity")
        self.count.setRange(1, 999)
        self.count.setPrefix("× ")
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName("coordinateAxis")
        self.axis.addItems(["X", "Y", "Z"])
        self.origin = QtWidgets.QLineEdit()
        self.origin.setObjectName("coordinateOrigin")
        self.origin.setPlaceholderText("datum letter or name (empty: model origin)")
        std, general = settings(App.ActiveDocument)
        self.layout.addRow("Method", self.type)
        self.layout.addRow("Nominal", self.nominal)
        self.layout.addRow("Tolerance class", self.fit)
        self.layout.addRow("", self.limits)
        self.layout.addRow("Upper (+)", self.upper)
        self.layout.addRow("Lower (−)", self.lower)
        self.layout.addRow("", self.envelope)
        self.layout.addRow("", self.basic)
        self.layout.addRow("Quantity", self.count)
        self.layout.addRow("Coordinate axis", self.axis)
        self.layout.addRow("Coordinate origin", self.origin)
        note = QtWidgets.QLabel(f"Standard: {'ISO GPS' if std == 'ISO' else 'ASME Y14.5'}; without a tolerance the "
                                f"dimension takes {general or 'no general tolerance (set one: PMI › Tolerancing)'}")
        note.setWordWrap(True)
        self.layout.addRow(note)
        self.uncertainty_row()
        self.shapes = shapes
        for combo in (self.type, self.axis):
            combo.currentIndexChanged.connect(lambda *_: self.nominal.setText(self.measure(shapes)))
        self.fit.textChanged.connect(self.show_fit)

    def show_fit(self, *_):
        t = self.fit.text().strip()
        if not t:
            self.limits.setText("")
            return
        try:
            n = float(self.nominal.text().split()[0])
            up, lo = iso.deviations(t, n)
            self.limits.setText(f"{t}: {pmi.deviation_text(up)} / {pmi.deviation_text(lo)} mm  "
                                f"({n + lo:.3f} to {n + up:.3f})")
        except (ValueError, IndexError) as e:
            self.limits.setText(str(e))

    def measure(self, shapes):
        try:
            if self.type.currentText() == "Angle" and len(shapes) == 2:
                import math
                da, db = _direction_of(shapes[0]), _direction_of(shapes[1])
                if da is None or db is None:
                    return "select two planar or cylindrical faces or straight edges"
                return f"{math.degrees(math.acos(min(1.0, abs(da.dot(db))))):.4f}°"
            if self.type.currentText() == "Coordinate" and shapes:
                axis_name = self.axis.currentText() if getattr(self, "axis", None) is not None else "X"
                axis = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0), "Z": App.Vector(0, 0, 1)}[axis_name]
                here = refs.locate(shapes[0], axis)
                origin = refs.locate(shapes[1], axis) if len(shapes) > 1 else 0.0
                return f"{axis_name} {here - origin:+.4f} mm"
            if self.type.currentText() == "Distance" and len(shapes) == 2:
                return f"{abs(refs.signed_distance(shapes[0], shapes[1], refs.default_axis(*shapes))):.4f} mm"
            if len(shapes) == 1 and refs.surface_kind(shapes[0]) in ("cylinder", "circle"):
                r = shapes[0].Surface.Radius if shapes[0].ShapeType == "Face" else shapes[0].Curve.Radius
                return f"{(2 * r if self.type.currentText() == 'Diameter' else r):.4f} mm"
        except Exception as e:
            return f"cannot measure: {e}"
        return "select one cylinder (diameter), two faces (distance or angle) or a feature (coordinate)"

    @staticmethod
    def _spin(name):
        s = QtWidgets.QDoubleSpinBox()
        s.setObjectName(name)
        s.setRange(0.0, 1000.0)
        s.setDecimals(4)
        s.setSingleStep(0.01)
        s.setSuffix(" mm")
        return s

    def values(self):
        return {"DimensionType": self.type.currentText(), "UpperDeviation": self.upper.value(),
                "LowerDeviation": self.lower.value(), "Fit": self.fit.text().strip(),
                "Envelope": self.envelope.isChecked(), "Basic": self.basic.isChecked(),
                "Quantity": self.count.value(), "Axis": self.axis.currentText(),
                "Origin": self.origin.text().strip()}


class LinearPanel(DimensionPanel):
    """NX's PMI Linear: a distance between two faces."""
    title = "PMI Linear Dimension"
    methods = ["Distance"]


class RadialPanel(DimensionPanel):
    """NX's PMI Radial: a cylinder's or circular edge's diameter (NX's Method Diameter) or radius."""
    title = "PMI Radial Dimension"
    methods = ["Diameter", "Radius"]


class AngularPanel(DimensionPanel):
    """NX's PMI Angular: the angle between two faces or edges, measured from the model."""
    title = "PMI Angular Dimension"
    methods = ["Angle"]


class CoordinatePanel(DimensionPanel):
    """NX's PMI Coordinate: a feature's coordinate along an axis from an origin (the second pick,
    or the model origin), measured from the model."""
    title = "PMI Coordinate Dimension"
    methods = ["Coordinate"]


class NotePanel(_Panel):
    """NX's PMI Note: the text, and a leader to the selected face."""
    title = "PMI Note"
    kind = "Note"

    def __init__(self):
        super().__init__()
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setObjectName("noteText")
        self.text.setPlaceholderText("The note; one line per line")
        self.layout.addRow("Text", self.text)
        self.status = QtWidgets.QLabel("")
        self.status.setObjectName("noteStatus")
        self.layout.addRow(self.status)

    def values(self):
        lines = [t.rstrip() for t in self.text.toPlainText().split("\n")]
        while lines and not lines[-1]:
            lines.pop()
        return {"Text": lines or [""]}

    def accept(self):
        if not "".join(self.values()["Text"]).strip():
            self.status.setText("Type the note's text first.")    # not a message box: the dialog stays usable
            return False
        return super().accept()


class CenterlinePanel(_Panel):
    """NX's Supplemental Geometry > Centerline: the axis of the selected cylindrical face."""
    title = "PMI Centerline"
    kind = "Centerline"

    def __init__(self):
        super().__init__()
        self.length = QtWidgets.QLabel(self.measure())
        self.length.setObjectName("centerlineLength")
        self.layout.addRow("Axis", self.length)

    def measure(self):
        try:
            shapes = [refs.resolve(o, s) for o, s in self.picks]
        except Exception as e:
            return f"cannot measure: {e}"
        if len(shapes) != 1 or refs.surface_kind(shapes[0]) not in ("cylinder", "circle"):
            return "select one cylindrical face"
        c, d = refs.cylinder_axis(shapes[0])
        return f"through ({c.x:.3f}, {c.y:.3f}, {c.z:.3f}) along ({d.x:.3f}, {d.y:.3f}, {d.z:.3f})"

    def values(self):
        return {}


class FramePanel(_Panel):
    """The same fields (and object names) as Drafting's Feature Control Frame dialog."""
    title = "PMI Feature Control Frame"
    kind = "Feature Control Frame"

    def __init__(self):
        super().__init__()
        self.characteristic = QtWidgets.QComboBox()
        self.characteristic.setObjectName("characteristic")
        self.characteristic.addItems([c.title() for c in gdt.CHARACTERISTICS])
        self.diameter = QtWidgets.QCheckBox("Ø zone")
        self.diameter.setObjectName("zoneDiameter")
        self.tolerance = QtWidgets.QLineEdit("0.1")
        self.tolerance.setObjectName("tolerance")
        self.modifier = self._modifier("materialCondition")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.diameter)
        row.addWidget(self.tolerance)
        row.addWidget(self.modifier)
        self.layout.addRow("Characteristic", self.characteristic)
        self.layout.addRow("Tolerance", row)
        self.datums = []
        for i, name in enumerate(("Primary", "Secondary", "Tertiary"), start=1):
            letter = QtWidgets.QLineEdit()
            letter.setObjectName(f"datum{i}")
            letter.setMaxLength(2)
            mod = self._modifier(f"datum{i}Modifier")
            trans = QtWidgets.QCheckBox("▷ translation")
            trans.setObjectName(f"datum{i}Translation")
            r = QtWidgets.QHBoxLayout()
            r.addWidget(letter)
            r.addWidget(mod)
            r.addWidget(trans)
            self.layout.addRow(f"{name} datum", r)
            self.datums.append((letter, mod, trans))
        # NX's Frame Style: a composite frame's lower row (FRTZF) refines the pattern's spacing
        self.style = QtWidgets.QComboBox()
        self.style.setObjectName("frameStyle")
        self.style.addItems(FRAME_STYLES)
        self.layout.addRow("Frame Style", self.style)
        self.lower_tol = QtWidgets.QLineEdit("")
        self.lower_tol.setObjectName("lowerTolerance")
        self.lower_mod = self._modifier("lowerMaterialCondition")
        r = QtWidgets.QHBoxLayout()
        r.addWidget(self.lower_tol)
        r.addWidget(self.lower_mod)
        self.layout.addRow("Lower row tolerance", r)
        self.lower_datums = QtWidgets.QLineEdit("")
        self.lower_datums.setObjectName("lowerDatums")
        self.lower_datums.setPlaceholderText("e.g. A (repeats the upper row's, in order)")
        self.layout.addRow("Lower row datums", self.lower_datums)

        def style_changed(*_):
            on = self.style.currentText() != "Single Frame"
            for w in (self.lower_tol, self.lower_mod, self.lower_datums):
                w.setEnabled(on)
        self.style.currentIndexChanged.connect(style_changed)
        style_changed()
        self.frame_modifiers = {}
        mods_row = QtWidgets.QHBoxLayout()
        for name in FRAME_MODIFIER_NAMES:
            box = QtWidgets.QCheckBox({"Projected Zone": "Ⓟ Projected", "Free State": "Ⓕ Free state",
                                       "Tangent Plane": "Ⓣ Tangent plane", "Combined Zone": "CZ",
                                       "Separate Zones": "SZ", "Unequally Disposed Zone": "UZ"}[name])
            box.setObjectName("modifier" + FRAME_MODIFIER_CODES[name])
            self.frame_modifiers[name] = box
            mods_row.addWidget(box)
        self.layout.addRow("Modifiers", mods_row)
        self.projected_height = QtWidgets.QLineEdit("")
        self.projected_height.setObjectName("projectedHeight")
        self.projected_height.setPlaceholderText("projection height, mm")
        self.layout.addRow("Ⓟ height", self.projected_height)
        self.unequal_offset = QtWidgets.QLineEdit("")
        self.unequal_offset.setObjectName("unequalOffset")
        self.unequal_offset.setPlaceholderText("UZ offset, mm")
        self.layout.addRow("UZ offset", self.unequal_offset)
        self.uncertainty_row()

    @staticmethod
    def _modifier(name):
        c = QtWidgets.QComboBox()
        c.setObjectName(name)
        c.addItems(MODIFIERS)
        return c

    def values(self):
        try:
            tol = float(self.tolerance.text().replace(",", "."))
        except ValueError:
            tol = 0.0
        ds = []
        for letter, m, trans in self.datums:
            t = letter.text().strip().upper()
            if t:
                ds.append(t + {"MMC": "(M)", "LMC": "(L)"}.get(m.currentText(), "")
                          + ("(T)" if trans.isChecked() else ""))
        def number(widget):
            try:
                return float(widget.text().replace(",", "."))
            except ValueError:
                return 0.0
        out = {"Characteristic": self.characteristic.currentText(), "Tolerance": tol,
               "ZoneDiameter": self.diameter.isChecked(), "MaterialCondition": self.modifier.currentText(),
               "DatumReferences": ds, "FrameStyle": self.style.currentText(),
               "FrameModifiers": [n for n, b in self.frame_modifiers.items() if b.isChecked()],
               "ProjectedHeight": number(self.projected_height),
               "UnequalOffset": number(self.unequal_offset)}
        if self.style.currentText() != "Single Frame":
            try:
                low = float(self.lower_tol.text().replace(",", "."))
            except ValueError:
                low = 0.0
            out.update(LowerTolerance=low, LowerMaterialCondition=self.lower_mod.currentText(),
                       LowerDatumReferences=[d.strip().upper() for d in self.lower_datums.text().replace("|", ",")
                                             .split(",") if d.strip()])
        return out


class DatumPanel(_Panel):
    title = "PMI Datum Feature Symbol"
    kind = "Datum Feature"

    def __init__(self):
        super().__init__()
        used = {getattr(o, "Letter", "") for o in all_pmi(App.ActiveDocument)} if App.ActiveDocument else set()
        nxt = next((c for c in "ABCDEFGHJKLMNPRSTUVWXYZ" if c not in used), "A")
        self.letter = QtWidgets.QLineEdit(nxt)
        self.letter.setObjectName("datumLetter")
        self.letter.setMaxLength(2)
        self.layout.addRow("Letter", self.letter)

    def values(self):
        return {"Letter": self.letter.text().strip().upper() or "A"}


class DatumTargetPanel(_Panel):
    """NX's PMI Datum Target: a point, line or area target establishing a datum."""
    title = "PMI Datum Target"
    kind = "Datum Target"

    def __init__(self):
        super().__init__()
        used = [(getattr(o, "Letter", ""), getattr(o, "TargetNumber", 0))
                for o in all_pmi(App.ActiveDocument)] if App.ActiveDocument else []
        self.letter = QtWidgets.QLineEdit("A")
        self.letter.setObjectName("datumLetter")
        self.letter.setMaxLength(2)
        self.number = QtWidgets.QSpinBox()
        self.number.setObjectName("targetNumber")
        self.number.setRange(1, 99)
        self.number.setValue(1 + max([n for letter, n in used if letter == "A"] or [0]))
        self.target_type = QtWidgets.QComboBox()
        self.target_type.setObjectName("targetType")
        self.target_type.addItems(["Point", "Line", "Area"])
        self.shape = QtWidgets.QComboBox()
        self.shape.setObjectName("targetShape")
        self.shape.addItems(["Circle", "Rectangle"])
        self.size = QtWidgets.QDoubleSpinBox()
        self.size.setObjectName("targetSize")
        self.size.setRange(0.0, 1000.0)
        self.size.setSuffix(" mm")
        self.length = QtWidgets.QDoubleSpinBox()
        self.length.setObjectName("targetLength")
        self.length.setRange(0.0, 1000.0)
        self.length.setSuffix(" mm")
        self.movable = QtWidgets.QCheckBox("Movable datum target")
        self.movable.setObjectName("movableTarget")
        for label, widget in (("Datum letter", self.letter), ("Target number", self.number),
                              ("Target type", self.target_type), ("Area shape", self.shape),
                              ("Area size (Ø / width)", self.size), ("Rectangle length", self.length)):
            self.layout.addRow(label, widget)
        self.layout.addRow(self.movable)
        self.location = []
        at = _target_start(self.picks)
        for axis, value in zip("XYZ", at or (0.0, 0.0, 0.0)):
            spin = QtWidgets.QDoubleSpinBox()
            spin.setObjectName(f"target{axis}")
            spin.setRange(-1e6, 1e6)
            spin.setDecimals(3)
            spin.setSuffix(" mm")
            spin.setValue(value)
            self.location.append(spin)
            self.layout.addRow(f"Location {axis}", spin)
        hint = QtWidgets.QLabel("Where the target seats, in model coordinates. It starts at the point you "
                                "clicked to select the face: click where the target goes, or type it.")
        hint.setWordWrap(True)
        self.layout.addRow(hint)
        self.uncertainty_row()

    def values(self):
        values = {"Letter": self.letter.text().strip().upper() or "A", "TargetNumber": self.number.value(),
                  "TargetType": self.target_type.currentText(), "TargetShape": self.shape.currentText(),
                  "TargetSize": self.size.value(), "TargetLength": self.length.value(),
                  "Movable": self.movable.isChecked()}
        if self.picks:
            values["TargetLocation"] = App.Vector(*[s.value() for s in self.location])
            values["TargetLocated"] = True
        return values

    def accept(self):
        if self.picks:
            values = self.values()
            problem = target_problem(App.ActiveDocument, self.picks, values["Letter"],
                                     values["TargetLocation"])
            if problem:
                QtWidgets.QMessageBox.information(self.form, self.title, problem)
                return False
        return super().accept()


def _target_start(picks):
    """(x, y, z) a new datum target starts at: the point clicked on the face, else its attachment point."""
    if not picks:
        return None
    try:
        for sel in Gui.Selection.getSelectionEx("", 0):
            if sel.PickedPoints:
                p = sel.PickedPoints[0]
                return p.x, p.y, p.z
    except Exception:
        pass
    try:
        p = refs.anchor(refs.resolve(*picks[0]))
        return p.x, p.y, p.z
    except Exception:
        return None


def target_problem(doc, picks, letter, point):
    """Why a datum target of this letter cannot seat at point, or None."""
    import Part
    try:
        shape = refs.resolve(*picks[0])
        gap = shape.distToShape(Part.Vertex(point))[0]
    except Exception as e:
        return f"The selected face cannot be measured ({e})."
    if gap > 0.01:
        return f"The location is {gap:.3f} mm off the selected face. Enter a point on the face."
    for o in all_pmi(doc):
        if o.PMIType == "Datum Target" and (o.Letter or "").strip().upper() == letter \
                and (App.Vector(o.Anchor) - point).Length < 0.01:
            return f"Datum target {letter}{o.TargetNumber} is already there. Move this one."
    return None


class SurfaceTexturePanel(_Panel):
    title = "PMI Surface Texture"
    kind = "Surface Texture"

    def __init__(self):
        super().__init__()
        self.parameter = QtWidgets.QComboBox()
        self.parameter.setObjectName("surfaceParameter")
        self.parameter.addItems(["Ra", "Rz"])
        self.value = QtWidgets.QDoubleSpinBox()
        self.value.setObjectName("surfaceValue")
        self.value.setRange(0.01, 1000.0)
        self.value.setValue(1.6)
        self.value.setSuffix(" µm")
        self.lower = QtWidgets.QDoubleSpinBox()
        self.lower.setObjectName("surfaceLower")
        self.lower.setRange(0.0, 1000.0)
        self.lower.setSuffix(" µm")
        self.cutoff = QtWidgets.QDoubleSpinBox()
        self.cutoff.setObjectName("surfaceCutoff")
        self.cutoff.setRange(0.0, 100.0)
        self.cutoff.setSuffix(" mm")
        self.lay = QtWidgets.QComboBox()
        self.lay.setObjectName("surfaceLay")
        self.lay.addItems(["", "=", "X", "M", "C", "R", "P"])
        self.process = QtWidgets.QLineEdit()
        self.process.setObjectName("surfaceProcess")
        self.process.setPlaceholderText("e.g. ground, milled")
        for label, widget in (("Parameter", self.parameter), ("Upper limit", self.value),
                              ("Lower limit (0 = none)", self.lower), ("Cutoff λc (0 = default)", self.cutoff),
                              ("Lay", self.lay), ("Process", self.process)):
            self.layout.addRow(label, widget)
        self.uncertainty_row()

    def values(self):
        return {"Parameter": self.parameter.currentText(), "Value": self.value.value(),
                "LowerValue": self.lower.value(), "Cutoff": self.cutoff.value(),
                "Lay": self.lay.currentText(), "Process": self.process.text().strip()}


class WeldPanel(_Panel):
    title = "PMI Weld"
    kind = "Weld"

    def __init__(self):
        super().__init__()
        self.weld_type = QtWidgets.QComboBox()
        self.weld_type.setObjectName("weldType")
        self.weld_type.addItems([w.title() if len(w) > 1 else w for w in pmi.WELD_TYPES])
        self.size = self._spin("weldSize")
        self.length = self._spin("weldLength")
        self.pitch = self._spin("weldPitch")
        self.contour = QtWidgets.QComboBox()
        self.contour.setObjectName("weldContour")
        self.contour.addItems(["None", "Flush", "Convex", "Concave"])
        self.finish = QtWidgets.QLineEdit()
        self.finish.setObjectName("weldFinish")
        self.finish.setPlaceholderText("ground, machined, chipped")
        self.other_side = QtWidgets.QCheckBox("Same weld on the other side")
        self.other_side.setObjectName("weldOtherSide")
        for label, widget in (("Weld type", self.weld_type), ("Size", self.size),
                              ("Length (0 = all along)", self.length), ("Pitch (0 = continuous)", self.pitch),
                              ("Contour", self.contour), ("Finish", self.finish)):
            self.layout.addRow(label, widget)
        self.layout.addRow(self.other_side)
        self.uncertainty_row()

    @staticmethod
    def _spin(name):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setObjectName(name)
        spin.setRange(0.0, 10000.0)
        spin.setSuffix(" mm")
        return spin

    def values(self):
        return {"WeldType": self.weld_type.currentText(), "WeldSize": self.size.value(),
                "WeldLength": self.length.value(), "WeldPitch": self.pitch.value(),
                "Contour": self.contour.currentText(), "Finish": self.finish.text().strip(),
                "OtherSide": self.other_side.isChecked()}


class EdgeConditionPanel(_Panel):
    title = "PMI Edge Condition"
    kind = "Edge Condition"

    def __init__(self):
        super().__init__()
        self.edge_kind = QtWidgets.QComboBox()
        self.edge_kind.setObjectName("edgeKind")
        self.edge_kind.addItems(["External", "Internal"])
        self.condition = QtWidgets.QComboBox()
        self.condition.setObjectName("edgeCondition")
        self.condition.addItems([c.title() for c in pmi.EDGE_CONDITIONS])
        self.size_min = WeldPanel._spin("edgeSizeMin")
        self.size_max = WeldPanel._spin("edgeSizeMax")
        for label, widget in (("Edge", self.edge_kind), ("Condition", self.condition),
                              ("Size min", self.size_min), ("Size max", self.size_max)):
            self.layout.addRow(label, widget)
        self.uncertainty_row()

    def values(self):
        return {"EdgeKind": self.edge_kind.currentText(), "Condition": self.condition.currentText(),
                "SizeMin": self.size_min.value(), "SizeMax": self.size_max.value()}


# ------------------------------------------------------------------ click placement and dragging
class PlacementSession:
    """Place a PMI label at the click, then drag it: press places (in the label's model-view
    plane), moving drags it live, release commits one transaction; Esc restores the offset the
    label had (its automatic place). The session logic takes model points, so it is testable
    without a mouse; the Coin callbacks below feed it the view's points."""

    def __init__(self, obj, view=None):
        self.obj = obj
        self.doc = getattr(obj, "Document", None)
        self.view = view
        self._remember()
        self.dragging = False
        self.done = False
        self._callbacks = []
        self._dialog = False
        self._paused = None                 # the scene whose selection waits for the placement

    def _remember(self):
        self.original = App.Vector(self.obj.LabelOffset)
        self.auto = bool(getattr(self.obj, "AutoPlaced", False))
        self.host = getattr(self.obj, "StackedUnder", None)

    def _alive(self):
        """False once the label is deleted or its document closed (any attribute then raises)."""
        try:
            return getattr(self.obj, 'Document', True) is not None
        except ReferenceError:
            return False

    def press(self, point):
        if not self._alive():
            self.cancel()
        if self.done:
            return
        if not self.dragging:
            self._remember()                     # other PMI may have been made, and laid out, since the session began
            self._transaction("open")            # the whole drag is one undo step
        self.dragging = True
        place_label(self.obj, point)

    def move(self, point):
        if not self._alive():
            self.cancel()
        if self.dragging and not self.done:
            place_label(self.obj, point)

    def release(self, point=None):
        if not self._alive():
            self.cancel()
        if self.done:
            return
        if self.dragging:
            if point is not None:
                place_label(self.obj, point)
            self._transaction("commit")
        self.dragging = False
        self.done = True
        self._uninstall()
        if placement.get("session") is self:
            placement["session"] = None

    def cancel(self):
        if self.done:
            return
        alive = self._alive()
        if alive and self.dragging:                 # without a press nothing was moved, and the label may have a newer place
            from . import pmi_draw
            place_label(self.obj, App.Vector(self.obj.Anchor) + self.original)     # what hangs under it goes back too
            pmi_draw.restore(self.obj, self.original, self.auto, self.host)
        if self.dragging:                   # a label deleted mid-drag stays deleted: commit, not abort
            self._transaction("abort" if alive else "commit")
        self.dragging = False
        self.done = True
        self._uninstall()
        if placement.get("session") is self:
            placement["session"] = None

    def _transaction(self, step):
        if self.doc is None:
            return
        try:
            if step == "open":
                self.doc.openTransaction("Move PMI Label")
            else:
                getattr(self.doc, step + "Transaction")()
        except ReferenceError:                  # the document was closed
            pass

    # Coin wiring (GUI only)
    def install(self):
        if not App.GuiUp or self.view is None:
            return False
        try:
            from pivy import coin
            self._callbacks = [
                (coin.SoMouseButtonEvent.getClassTypeId(), self._mouse),
                (coin.SoLocation2Event.getClassTypeId(), self._motion),
                (coin.SoKeyboardEvent.getClassTypeId(), self._key)]
            for kind, cb in self._callbacks:
                self.view.addEventCallbackPivy(kind, cb)
            self._pause_selection()
            self._dialog = bool(Gui.Control.activeDialog())
            return True
        except Exception as e:
            self._uninstall()
            App.Console.PrintWarning(f"NXStyle PMI: click placement unavailable ({e}); "
                                     "the label keeps its automatic place\n")
            return False

    def _uninstall(self):
        if self.view is not None:
            for kind, cb in self._callbacks:
                try:
                    self.view.removeEventCallbackPivy(kind, cb)
                except Exception:
                    pass
        self._callbacks = []
        scene, self._paused = self._paused, None
        if scene is not None:
            scene.getField("selectionEnabled").setValue(True)

    def _pause_selection(self):
        """FreeCAD's selection node keeps MB1's release to itself over anything it can select, and the label always is
        under the pointer: the placement would never end (measured, 1.1.4). So it selects nothing meanwhile."""
        scene = self.view.getSceneGraph()
        field = scene.getField("selectionEnabled")
        if field is not None and field.getValue():
            field.setValue(False)
            self._paused = scene              # the node, not its field: it stays alive when the view closes

    def _point(self, event):
        """The clicked point in the label's model-view plane, along the camera ray. getPoint alone is a
        point on the focal plane: right only when the view looks straight at the label's plane."""
        from . import pmi_views
        pos = event.getPosition()
        point = self.view.getPoint(pos[0], pos[1])
        if not self._alive():
            return point
        if self.view.getCameraType() == "Perspective":
            eye = App.Vector(*self.view.getCameraNode().position.getValue().getValue())
            ray = point - eye
        else:
            ray = self.view.getViewDirection()
        hit = pmi_views.ray_to_plane(tuple(point), tuple(ray), tuple(self.obj.Anchor), *view_of(self.obj))
        if hit is None:
            from .navigation import status
            status("The label's plane is seen edge-on; rotate the view to place it where you click")
            return point
        return App.Vector(*hit)

    # FreeCAD calls these with the scene's SoEventCallback node; the event is inside it.
    def _mouse(self, node):
        from pivy import coin
        event = node.getEvent()
        if event.getButton() != coin.SoMouseButtonEvent.BUTTON1:
            return
        if event.getState() == coin.SoButtonEvent.DOWN:
            self.press(self._point(event))
        elif self.dragging:
            self.release(self._point(event))

    def _motion(self, node):
        if self.dragging:
            self.move(self._point(node.getEvent()))
            return
        dialog = bool(Gui.Control.activeDialog())
        if dialog and not self._dialog:         # another command wants the next click: the label keeps its place
            self.cancel()
        self._dialog = dialog

    def _key(self, node):
        from pivy import coin
        event = node.getEvent()
        if event.getKey() == coin.SoKeyboardEvent.ESCAPE and \
                event.getState() == coin.SoButtonEvent.DOWN:
            self.cancel()


placement = {"session": None}


def start_placement(obj):
    """Begin click placement of obj's label in the active view (NX: click where the PMI goes)."""
    if placement.get("session") is not None:
        placement["session"].cancel()
    view = None
    if App.GuiUp:
        try:
            view = Gui.ActiveDocument.ActiveView
        except Exception:
            view = None
    session = PlacementSession(obj, view)
    placement["session"] = session
    if view is not None and session.install():
        try:
            from .navigation import status
            status("Click where the PMI label goes; drag to move it, Esc keeps the automatic place")
        except Exception:
            pass
    return session


# ------------------------------------------------------------------ reports
def annotations(doc):
    """pmi.py dicts of every PMI in the document, numbered in creation order (numbers written back)."""
    objs = all_pmi(doc)
    anns = [semantic(o) for o in objs]
    pmi.number(anns, general=settings(doc)[1])
    numbered = [(o, a["number"]) for o, a in zip(objs, anns) if o.Number != a["number"]]
    for o, n in numbered:
        o.Number = n
    if numbered:
        from . import pmi_draw
        pmi_draw.arrange(doc)               # the balloons make the labels wider
    return anns


def datum_targets(doc, letter):
    """The drf.py feature a datum established by targets gives, or None."""
    targets = []
    for o in all_pmi(doc):
        if o.PMIType != "Datum Target" or (o.Letter or "").strip().upper() != letter:
            continue
        picks = [(p, s) for p, subs in o.References for s in (subs or [""])]
        try:
            shape = refs.resolve(*picks[0])
            if refs.surface_kind(shape) == "plane":
                normal = refs.plane_normal(shape)
            else:                              # radial: the target may sit anywhere along the axis
                c, d = refs.cylinder_axis(shape)
                r = App.Vector(o.Anchor) - c
                normal = (r - d * r.dot(d)).normalize()
        except Exception:
            continue
        targets.append((o.TargetType.lower(), tuple(o.Anchor), tuple(normal), bool(o.Movable)))
    return ("targets", targets, None) if targets else None


def datum_feature(o):
    """The drf.py feature a Datum Feature Symbol's face gives: a plane (outward normal), a cylinder's axis,
    or None for other geometry."""
    picks = [(p, s) for p, subs in o.References for s in (subs or [""])]
    if not picks:
        return None
    try:
        shape = refs.resolve(*picks[0])
    except Exception:
        return None
    kind = refs.surface_kind(shape)
    if kind == "plane":
        return "plane", tuple(refs.anchor(shape)), tuple(refs.plane_normal(shape))
    if kind in ("cylinder", "circle"):
        c, d = refs.cylinder_axis(shape)
        return "axis", tuple(c), tuple(d)
    return None


def frames(doc):
    """[(frame text, datum letters, drf report)] of every distinct datum system the frames refer to."""
    from . import drf
    feats = {}
    for o in all_pmi(doc):
        if o.PMIType == "Datum Feature" and o.Letter.strip():
            f = datum_feature(o)
            if f is not None:
                feats.setdefault(o.Letter.strip().upper(), f)
        elif o.PMIType == "Datum Target" and o.Letter.strip():
            letter = o.Letter.strip().upper()
            if letter not in feats:
                f = datum_targets(doc, letter)
                if f is not None:
                    feats[letter] = f
    out, seen = [], set()
    for o in all_pmi(doc):
        if o.PMIType != "Feature Control Frame":
            continue
        letters = tuple(parse_datum(d)[0] for d in o.DatumReferences if d.strip())
        if not letters or letters in seen:
            continue
        seen.add(letters)
        missing = [x for x in letters if x not in feats]
        if missing:
            out.append((o.Label, letters, f"{' | '.join(letters)}: no datum feature symbol (or no plane or cylinder) "
                                          f"for {', '.join(missing)}"))
            continue
        out.append((o.Label, letters, drf.report(list(letters), [feats[x] for x in letters])))
    return out


def plan_text(doc):
    anns = annotations(doc)
    doc.recompute()
    std, general = settings(doc)
    text = pmi.report(anns, title=f"PMI of {doc.Label}: inspection plan, functional gauge, checks", standard=std,
                      general=general)
    systems = frames(doc)
    if systems:
        text += ("\n\nDatum reference frames (degrees of freedom, Drake 5.9.7: a plane arrests 3, 2 or 1 in order of "
                 "precedence, an axis up to 4):\n" + "\n".join(f"  {r}" for _, _, r in systems))
    return text


def stack_values(o, part="tolerance"):
    """(nominal, plus, minus) a stack-up row takes from a PMI object (Fischer's conversions): a
    dimension's deviations, from its ISO 286 class or the part's ISO 2768 general tolerance if it
    has none of its own. Raises ValueError for an invalid PMI: its values are not current."""
    require_valid(o)
    a = semantic(o)
    general = settings(o.Document)[1]
    if a["kind"] == "dimension":
        # a deviation that cannot be determined (an angle with no general tolerance, a bad fit
        # class) propagates: stackup_ui.evaluate records it as a problem and invalidates the
        # stack, instead of a silent zero-tolerance contributor
        p, m, _ = pmi.deviations(a, general)
        return a["nominal"], p, m
    if a["kind"] == "fcf":
        if part == "bonus":
            size = next((s for s in (semantic(p) for p in all_pmi(o.Document)) if s["kind"] == "dimension"
                         and not s.get("basic") and s["feature"] == a["feature"]), None)
            if size is None or not a.get("modifier"):
                return 0.0, 0.0, 0.0
            lo, hi = pmi.size_limits(size, general)
            return 0.0, (hi - lo) / 2, (hi - lo) / 2
        return 0.0, a["tolerance"] / 2, a["tolerance"] / 2
    return None


def stack_rows(o, axis=None):
    """Stack-up rows (and picks for measured ones) for a selected PMI object."""
    if not isinstance(getattr(o, "Proxy", None), PMIFeature):
        return []
    a = semantic(o)
    picks = [(p, s) for p, subs in o.References for s in (subs or [""])]
    if a["kind"] == "dimension" and a["dim_type"] == "distance" and len(picks) == 2:
        return [({"name": f"{o.Label}", "part": picks[0][0].Label, "measured": True, "pmi": o.Name,
                  "kind": "dimension", "source": f"PMI {pmi.text(a)}"}, picks)]
    if a["kind"] == "dimension":
        return [({"name": o.Label, "part": picks[0][0].Label if picks else "", "pmi": o.Name, "direction": 1,
                  "kind": "dimension", "source": f"PMI {pmi.text(a)}"}, [])]
    if a["kind"] == "fcf":
        kind = {"position": "position"}.get(a["characteristic"],
                                            "profile" if "profile" in a["characteristic"] else
                                            "orientation" if a["characteristic"] in pmi.ORIENTATION else
                                            "runout" if a["characteristic"] in pmi.RUNOUT else "other")
        rows = [({"name": f"{a['characteristic'].title()} {o.Label}", "part": picks[0][0].Label if picks else "",
                  "pmi": o.Name, "nominal": 0.0, "direction": 1, "kind": kind,
                  "source": f"PMI {pmi.text(a)}: zone / 2"}, [])]
        if a.get("modifier"):
            rows.append(({"name": f"Bonus {o.Label}", "part": picks[0][0].Label if picks else "", "pmi": o.Name,
                          "pmi_part": "bonus", "nominal": 0.0, "direction": 1, "kind": "bonus",
                          "source": "PMI size tolerance / 2"}, []))
        return rows
    return []


# ------------------------------------------------------------------ Drafting: Inherit PMI
def project(view, p):
    """A model point on the sheet (mm, relative to the page), through the view's projection: in the
    view's own (unscaled, centred) coordinates like its edges, then scaled onto the sheet."""
    # (TechDraw's projectPoint gives the projection without the view's centring: measured, FreeCAD 1.1.4,
    # the top of a part 0..38 high projects to y 38 in a front view whose edges run from -19 to 19)
    from .gdt_ui import view_origin
    vx, vy, s = view_origin(view)
    q = view_xy(view, p)
    return vx + q.x * s, vy + q.y * s


def view_frame(view):
    """The view's paper axes in the model: x along XDirection, y = Direction x XDirection."""
    d = App.Vector(view.Direction).normalize()
    x = App.Vector(view.XDirection).normalize()
    return x, d.cross(x), d


_centres = {}


def view_centre(view):
    """Where TechDraw centres a view: the middle of the source's exact bounding box in the view's own
    axes. (A plain BoundBox is padded around curved faces: the axis of a Ø25 body came out 0.019 mm off.)"""
    import Part
    key = (view.Name, tuple(view.Direction), tuple(view.XDirection), tuple(id(s) for s in view.Source),
           tuple(float(s.Shape.Volume) if hasattr(s, "Shape") else 0.0 for s in view.Source))
    if key in _centres:
        return _centres[key]
    x, y, d = view_frame(view)
    m = App.Matrix(x.x, x.y, x.z, 0, y.x, y.y, y.z, 0, d.x, d.y, d.z, 0, 0, 0, 0, 1)
    shape = Part.makeCompound([s.Shape for s in view.Source if hasattr(s, "Shape")]).copy()
    shape.transformShape(m)
    try:
        bb = shape.optimalBoundingBox(False, False)
    except Exception:
        bb = shape.BoundBox
    _centres[key] = (bb.Center.x, bb.Center.y)
    return _centres[key]


def view_xy(view, p):
    """A model point in the view's own coordinates: centred and unscaled, like its edges."""
    x, y, _ = view_frame(view)
    cx, cy = view_centre(view)
    return App.Vector(p.dot(x) - cx, p.dot(y) - cy, 0)


def _line_dist(p, a, b):
    """Distance of 2D point p from the infinite line through a and b."""
    d = b - a
    if d.Length < 1e-12:
        return (p - a).Length
    d.normalize()
    w = p - a
    return (w - d * w.dot(d)).Length


def edge_for_face(view, shape):
    """(index, edge) of the view edge that shows a face edge-on: a plane square to the paper as a line on
    its trace, a cylinder seen from the side as a silhouette line a radius from its axis. None when the
    view does not show the face that way."""
    d = App.Vector(view.Direction).normalize()
    k = refs.surface_kind(shape)
    lines = [(i, e) for i, e in _view_edges(view) if not hasattr(e.Curve, "Radius") and len(e.Vertexes) >= 2]
    if k == "plane":
        n = refs.plane_normal(shape)
        if abs(n.dot(d)) > 0.05:
            return None
        p0 = refs.anchor(shape)
        t = n.cross(d).normalize()
        a, b = view_xy(view, p0), view_xy(view, p0 + t * 10.0)
        cands = [(i, e) for i, e in lines
                 if _line_dist(e.Vertexes[0].Point, a, b) < 1e-3 and _line_dist(e.Vertexes[-1].Point, a, b) < 1e-3]
        P = view_xy(view, p0)
        return min(cands, key=lambda ie: ((ie[1].Vertexes[0].Point + ie[1].Vertexes[-1].Point) * 0.5 - P).Length,
                   default=None)
    if k in ("cylinder", "circle"):
        c, ax = refs.cylinder_axis(shape)
        if abs(ax.dot(d)) > 0.05:
            why["last"] = f"cylinder axis at {abs(ax.dot(d)):.3f} to the view direction"
            return None
        r = shape.Surface.Radius if shape.ShapeType == "Face" else shape.Curve.Radius
        a, b = view_xy(view, c), view_xy(view, c + ax * 10.0)
        u = (b - a).normalize()
        cands, seen = [], []
        for i, e in lines:
            v = e.Vertexes[-1].Point - e.Vertexes[0].Point
            if v.Length < 1e-9 or abs(abs(App.Vector(v).normalize().dot(u)) - 1) > 1e-6:
                continue
            gap = _line_dist(e.Vertexes[0].Point, a, b)
            seen.append(round(gap, 4))
            if abs(gap - r) < 1e-3:
                cands.append((i, e))
        why["last"] = (f"r {r:g}, axis in the view {a} -> {b}, {len(lines)} lines, parallel ones at "
                       f"{sorted(seen)} from the axis")
        return min(cands, key=lambda ie: ie[1].Vertexes[0].Point.x, default=None)     # the left silhouette
    why["last"] = f"a {k}"
    return None


why = {}


INHERIT_MODES = ["From Model View", "Aligned to Drawing (Entire Part)"]


def inherit_mode(view):
    """NX's Inherit PMI setting of a drawing view (Settings > Common > PMI), as a property of the view."""
    if "NX_InheritPMI" not in view.PropertiesList:
        view.addProperty("App::PropertyEnumeration", "NX_InheritPMI", "NX",
                         "Which PMI Inherit PMI brings: those of the model view this view looks along (and those "
                         "shown in all views), or every PMI whose plane faces this view")
        view.NX_InheritPMI = INHERIT_MODES
        view.NX_InheritPMI = INHERIT_MODES[0]
    return view.NX_InheritPMI


def pmi_for_view(view, mode=None):
    """(PMI a drawing view inherits, how it chose them). From Model View: the PMI of the model view that
    looks the way this drawing view does (TechDraw's Direction points at the viewer, a model view's into
    the part), else as Aligned to Drawing; Aligned to Drawing (Entire Part): every PMI whose plane faces
    the view, whichever model view it is in (Wünsch, Pilz and Vajna, NX für Einsteiger 6.10)."""
    from . import pmi_views
    doc = view.Document
    mode = mode or inherit_mode(view)
    look = App.Vector(view.Direction)
    if look.Length < 1e-12:
        return all_pmi(doc), "all PMI"
    look = App.Vector(-look.x, -look.y, -look.z).normalize()
    if mode == INHERIT_MODES[0]:
        match = next((v for v in model_views(doc)
                      if (App.Vector(v.Direction).normalize() - look).Length < 1e-6), None)
        if match is not None:
            return ([p for p in all_pmi(doc) if pmi_views.shown([v.Name for v in p.Views or []], match.Name)],
                    f"from model view {match.Label}")
    picked = []
    for p in all_pmi(doc):
        d = App.Vector(*view_of(p)[0]).normalize()
        if abs(d.dot(look)) > 1 - 1e-6:
            picked.append(p)
    return picked, "aligned to the drawing (entire part)"


def inherit(view, objs=None, refresh=True):
    """Put the model's PMI on a drawing view: diameters and distances as TechDraw dimensions on the edges
    that show their faces, with the PMI's ISO class or tolerance, stacked outside the view; datum symbols on
    the edge that shows their face; a frame under its feature's size dimension, or against that edge.
    What the sheet shows already is brought up to date first (refresh_inherited).
    Returns (created objects, skipped PMI with the reason)."""
    from . import gdt_ui
    page = gdt_ui.owning_page(view)
    doc = view.Document
    made, skipped = [], []
    if not wait_for_lines(view):
        objs = objs if objs is not None else all_pmi(doc)
        skipped = [(o.Label, f"the view has no lines: TechDraw had not drawn it after {LINES_WAIT_S} s")
                   for o in objs]
        last_inherit[view.Name] = skipped
        return made, skipped
    anns = {a["id"]: a for a in annotations(doc)}
    refreshed = refresh_inherited(doc, page) if refresh else set()
    on_sheet = {getattr(v, "NX_Pmi", "") for v in page.Views}
    objs = objs if objs is not None else all_pmi(doc)
    # dimensions first, so a frame can go under its feature's size dimension
    for o in sorted(objs, key=lambda o: o.PMIType != "Dimension"):
        if o.Name in on_sheet:                  # one PMI is shown once on a sheet, in the first view that shows it
            skipped.append((o.Label, "already on this sheet" + (", updated" if o.Name in refreshed else "")))
            continue
        a = anns.get(o.Name) or semantic(o)
        if not pmi.is_valid(a):
            skipped.append((o.Label, f"not valid, its values are not current: {a.get('invalid', '')}"))
            continue
        if a["kind"] == "dimension":
            dim = inherit_dimension(view, page, o, a) if a["dim_type"] in ("distance", "diameter", "radius") \
                else None
            if dim is None and a["dim_type"] in ("angle", "coordinate"):
                # no TechDraw dimension is made for these here: the callout goes on the sheet as a
                # note beside the view, tagged and refreshed like the other inherited PMI
                ann = inherit_note(view, page, o, dict(a, text=pmi.text(a)))
                gdt_ui.tag(ann, pmi=o.Name)
                mark_inherited(ann, o, view)
                made.append(ann)
                on_sheet.add(o.Name)
            elif dim is None:
                skipped.append((o.Label, "no matching edge in this view"))
            else:
                made.append(dim)
                on_sheet.add(o.Name)
            continue
        if a["kind"] in ("datum_target", "surface_texture", "weld", "edge_condition"):
            sym = inherit_symbol(view, page, o, a)
            gdt_ui.tag(sym, pmi=o.Name)
            mark_inherited(sym, o, view)
            made.append(sym)
            on_sheet.add(o.Name)
            continue
        if a["kind"] in ("note", "centerline"):
            ann = inherit_note(view, page, o, a) if a["kind"] == "note" else inherit_centerline(view, page, o, a)
            if ann is None:
                skipped.append((o.Label, "its axis points at the viewer in this view (a center mark shows it)"))
                continue
            gdt_ui.tag(ann, pmi=o.Name)
            mark_inherited(ann, o, view)
            made.append(ann)
            on_sheet.add(o.Name)
            continue
        picks = [(p, s) for p, subs in o.References for s in (subs or [""])]
        try:
            shape = refs.resolve(*picks[0])
        except Exception as e:
            skipped.append((o.Label, str(e)))
            continue
        if a["kind"] == "fcf":
            size_dim = size_dimension_on(page, o)
            params = {"characteristic": a["characteristic"], "tolerance": f"{a['tolerance']:g}",
                      "diameter": a["diameter"], "modifier": a["modifier"], "datums": [tuple(d) for d in a["datums"]],
                      "modifiers": pmi.frame_modifiers(a),
                      "projected_height": f"{a.get('projected_height', 0):g}" if a.get("projected_height") else "",
                      "unequal_offset": f"{a.get('unequal_offset', 0):g}" if a.get("unequal_offset") else ""}
            low = pmi.lower(a)
            if low:                             # a two-row frame keeps its lower row on the drawing
                params["lower"] = (f"{low['tolerance']:g}", low.get("modifier", ""),
                                   [tuple(d) for d in low.get("datums", [])])
                params["composite"] = pmi.composite(a)
            if size_dim is not None:
                sym = gdt_ui.place_frame(params, page, "dimension", size_dim)
            else:
                hit = edge_for_face(view, shape)
                if hit is None:
                    skipped.append((o.Label, "its face is not seen edge-on in this view"))
                    continue
                sym = gdt_ui.place_frame(params, page, "edge", (view, hit[1]))
        else:
            hit = edge_for_face(view, shape)
            if hit is None:
                skipped.append((o.Label, f"its face is not seen edge-on in this view ({why.get('last', '')})"))
                continue
            sym = gdt_ui.place_datum(a["letter"], page, "edge", (view, hit[1]))
        gdt_ui.tag(sym, pmi=o.Name)
        mark_inherited(sym, o, view)
        made.append(sym)
        on_sheet.add(o.Name)
    for dim in made:
        if dim.isDerivedFrom("TechDraw::DrawViewDimension"):
            mark_inherited(dim, doc.getObject(dim.NX_Pmi), view)
    note = tolerancing_note(page)
    if note is not None:
        made.append(note)
    doc.recompute()
    last_inherit[view.Name] = skipped
    return made, skipped


last_inherit = {}
last_inherit_how = {}
LINES_WAIT_S = 30
TURN_COUNTS_S = 0.5


def wait_for_lines(view, timeout_s=LINES_WAIT_S):
    """Whether the view has its lines, waiting for them as a user waits for the view to appear. In the GUI
    TechDraw draws a new or changed view in a background thread, and its edges are empty until then: Inherit
    PMI right after creating the views placed nothing ("no matching edge" for circles the PDF shows).

    Other work may run in the same turn of the event loop, above all the refresh of the inherited annotations after a
    PMI changed (15 to 34 s measured, two dimensions). It is not time TechDraw had: a turn counts as TURN_COUNTS_S at
    most, else one such turn uses up the limit and Inherit PMI gives up on a view whose lines are there a moment
    later."""
    if view.getVisibleEdges():
        return True
    if not App.GuiUp:                  # without the GUI the recompute draws the view
        return False
    import time
    waited = 0.0
    while waited < timeout_s:
        turn = time.monotonic()
        QtWidgets.QApplication.processEvents()
        if view.getVisibleEdges():
            return True
        time.sleep(0.02)
        waited += min(time.monotonic() - turn, TURN_COUNTS_S)
    return False


# ---------------------------------------------- inherited annotations follow their PMI
def _tag(obj, name, value, doc):
    if name not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", name, "NX", doc)
    setattr(obj, name, value)


def mark_inherited(ann, o, view):
    """Remember what an inherited annotation was made from: the PMI's callout then, and its view."""
    if ann is None or o is None:
        return
    _tag(ann, "NX_PmiCallout", o.Callout, "The PMI's callout when this annotation was made from it")
    _tag(ann, "NX_View", view.Name, "The drawing view it was inherited into")


def inherited(doc, page=None):
    """[(annotation, page, PMI name)] of the annotations Inherit PMI made (not the tolerancing note)."""
    out = []
    for p in ([page] if page is not None else [o for o in doc.Objects if o.isDerivedFrom("TechDraw::DrawPage")]):
        for v in p.Views:
            name = getattr(v, "NX_Pmi", "")
            if name and name != "tolerancing-note":
                out.append((v, p, name))
    return out


def stale_inherited(doc, page=None):
    """[(annotation, reason)] of inherited annotations that no longer show their PMI as it is: the PMI was
    deleted, is not valid, or its callout changed (a fit, a tolerance, a datum letter, a lower row)."""
    out = []
    for ann, _, name in inherited(doc, page):
        o = doc.getObject(name)
        if o is None:
            out.append((ann, f"its PMI {name} was deleted"))
        elif not valid(o):
            out.append((ann, f"its PMI {o.Label} is not valid ({o.Callout})"))
        elif "NX_PmiCallout" in ann.PropertiesList and ann.NX_PmiCallout != o.Callout:
            out.append((ann, f"{o.Label} changed: '{ann.NX_PmiCallout}' is now '{o.Callout}'"))
    return out


def refresh_inherited(doc, page=None):
    """Bring the inherited annotations up to date: one whose PMI changed is made again from it, where the
    drafter had placed it; one whose PMI was deleted goes. One whose PMI is not valid stays as it is and
    stays reported by stale_inherited (a release package refuses it). Returns the names of the PMI updated."""
    done = set()
    for ann, pg, name in inherited(doc, page):
        o = doc.getObject(name)
        if o is None:
            doc.removeObject(ann.Name)
            continue
        if not valid(o) or "NX_PmiCallout" not in ann.PropertiesList or ann.NX_PmiCallout == o.Callout:
            continue
        if ann.isDerivedFrom("TechDraw::DrawViewDimension") and ann.References2D:
            view = ann.References2D[0][0]
        else:
            view = doc.getObject(getattr(ann, "NX_View", "")) or next(
                (v for v in pg.Views if v.isDerivedFrom("TechDraw::DrawViewPart")), None)
        if view is None:
            continue
        x, y = float(ann.X), float(ann.Y)
        ann.NX_Pmi = ""             # the page lists a removed view until it recomputes (measured: the new one
        doc.removeObject(ann.Name)  # was then skipped as "already on this sheet")
        made, skipped = inherit(view, [o], refresh=False) if (pg.Name, name) not in done else ([], [])
        for m in made:
            if getattr(m, "NX_Pmi", "") == name and getattr(m, "NX_Kind", "") != "centerline":
                m.X, m.Y = x, y                    # where the drafter had it (a centerline goes where its axis is)
        last_refresh[name] = {"view": view.Name, "made": [m.Name for m in made], "skipped": skipped}
        done.add((pg.Name, name))
    if done:
        doc.recompute()
    return {name for _, name in done}


_pending_refresh = set()
last_refresh = {}                    # PMI name -> what its last refresh made or skipped; "error": a failure


def schedule_refresh(doc):
    """Refresh the document's inherited annotations once the current recompute is over (changing other
    objects from inside a recompute is not safe)."""
    if not App.GuiUp or doc.Name in _pending_refresh:
        return
    _pending_refresh.add(doc.Name)

    def run():
        _pending_refresh.discard(doc.Name)
        if doc.Name in App.listDocuments() and inherited(doc):
            try:
                refresh_inherited(doc)
            except Exception as e:
                import traceback
                last_refresh["error"] = traceback.format_exc()
                App.Console.PrintWarning(f"NXStyle: inherited PMI not updated: {e}\n")
    QtCore.QTimer.singleShot(0, run)


def size_dimension_on(page, o):
    """The inherited TechDraw dimension of the same feature's size, if the sheet has one."""
    key = feature_key(o)
    for v in page.Views:
        name = getattr(v, "NX_Pmi", "")
        if not name or not v.isDerivedFrom("TechDraw::DrawViewDimension"):
            continue
        p = o.Document.getObject(name)
        if p is not None and getattr(p, "PMIType", "") == "Dimension" and not p.Basic and feature_key(p) == key \
                and p.DimensionType in ("Diameter", "Radius"):
            return v
    return None


def tolerancing_note(page):
    """The drawing's tolerancing note near the title block (ISO: 'Tolerancing ISO 8015', 'General
    tolerances ISO 2768-mK'); one per sheet, updated in place. None when the sheet's title block has
    a general tolerances field that is filled in: it says so there (Populate Title Block)."""
    doc = page.Document
    std, general = settings(doc)
    lines = (["Tolerancing ISO 8015"] if std == "ISO" else ["Dimensioning and tolerancing per ASME Y14.5"])
    if general:
        lines.append(f"General tolerances {general}")
    note = next((v for v in page.Views if getattr(v, "NX_Pmi", "") == "tolerancing-note"), None)
    try:
        in_title_block = bool(dict(page.Template.EditableTexts).get("general_tolerances", "").strip())
    except Exception:
        in_title_block = False
    if in_title_block:
        if note is not None:
            doc.removeObject(note.Name)
        return None
    if note is None:
        note = doc.addObject("TechDraw::DrawViewAnnotation", "TolerancingNote")
        page.addView(note)
        note.addProperty("App::PropertyString", "NX_Pmi", "NX", "What this annotation is")
        note.NX_Pmi = "tolerancing-note"
        try:
            w, h = float(page.Template.Width), float(page.Template.Height)
        except Exception:
            w, h = 297.0, 210.0
        note.X, note.Y = w - 95.0, 62.0 if h < 300 else 80.0
        note.TextSize = 3.5
    note.Text = lines
    return note


def _view_edges(view, hidden=False):
    """(index, edge) of the view's visible edges; with hidden, of the hidden ones a view drawing hidden lines (Hard
    Hidden) shows dashed. TechDraw numbers the visible edges first, then the hidden ones."""
    n = len(view.getVisibleEdges())
    rng = range(n)
    if hidden:
        rng = range(n, n + len(view.getHiddenEdges())) if getattr(view, "HardHidden", False) else range(0)
    out = []
    for i in rng:
        try:
            out.append((i, view.getEdgeByIndex(i)))
        except Exception:
            continue
    return out


def inherit_dimension(view, page, o, a):
    """A TechDraw dimension for a PMI diameter or distance, on the view edges that show its faces."""
    doc = view.Document
    s = edge_scale(view)
    edges = _view_edges(view)
    refs_2d = []
    dtype = None
    if a["dim_type"] in ("diameter", "radius"):
        r = a["nominal"] / (2 if a["dim_type"] == "diameter" else 1)
        # a circle the view shows, else one it draws dashed (a view with hidden lines on: NX dimensions those too)
        for i, e in edges + _view_edges(view, hidden=True):
            if hasattr(e.Curve, "Radius") and abs(e.Curve.Radius - r * s) < 1e-4 * max(1, r):
                refs_2d = [(view, f"Edge{i}")]
                dtype = "Diameter" if a["dim_type"] == "diameter" else "Radius"
                break
        if not refs_2d:
            # a cylinder seen from the side: two parallel lines a diameter apart
            lines = [(i, e) for i, e in edges if not hasattr(e.Curve, "Radius")]
            for k, (i, e) in enumerate(lines):
                for j, f in lines[k + 1:]:
                    if _parallel_gap(e, f) is not None and abs(_parallel_gap(e, f) - 2 * r * s) < 1e-3:
                        v = e.Vertexes[-1].Point - e.Vertexes[0].Point
                        refs_2d = [(view, f"Edge{i}"), (view, f"Edge{j}")]
                        dtype = "DistanceX" if abs(v.y) > abs(v.x) else "DistanceY"
                        break
                if refs_2d:
                    break
    else:
        target = a["nominal"] * s
        pa = project(view, App.Vector(o.Anchor))
        pb = project(view, App.Vector(o.Anchor2))
        best = None
        # the faces seen edge-on as lines the view shows; else (a bore's floor inside the part) as dashed hidden lines
        for pool in (edges, edges + _view_edges(view, hidden=True)):
            lines = [(i, e) for i, e in pool if not hasattr(e.Curve, "Radius")]
            for k, (i, e) in enumerate(lines):
                for j, f in lines[k + 1:]:
                    g = _parallel_gap(e, f)
                    if g is None or abs(g - target) > 1e-3:
                        continue
                    # prefer the pair nearest the PMI's own attachment points
                    ce, cf = _centre(view, e), _centre(view, f)
                    score = min(_d(ce, pa) + _d(cf, pb), _d(ce, pb) + _d(cf, pa))
                    if best is None or score < best[0]:
                        best = (score, i, j, e)
            if best is not None:
                break
        if best is not None:
            _, i, j, e = best
            v = e.Vertexes[-1].Point - e.Vertexes[0].Point
            dtype = "DistanceX" if abs(v.y) > abs(v.x) else "DistanceY"
            refs_2d = [(view, f"Edge{i}"), (view, f"Edge{j}")]
    if not refs_2d:
        return None
    dim = doc.addObject("TechDraw::DrawViewDimension", "Dimension")
    dim.Type = dtype
    dim.References2D = refs_2d
    dim.MeasureType = "Projected"
    page.addView(dim)
    # the dimension's own tolerance or ISO 286 class; one covered by the general tolerance shows none
    # (the title block note covers it)
    try:
        plus, minus, _ = pmi.deviations(a)
    except ValueError:
        plus, minus = 0.0, 0.0
    if a.get("basic"):
        dim.TheoreticalExact = True
    elif plus or minus:
        # the deviations as text: TechDraw's own formatting follows the unit schema, which writes 0.05 mm as
        # 50 µm ("± 50" on the sheet, an H7 bore's +0.018 as "+18")
        over, under, equal = pmi.sheet_deviations(plus, minus)
        dim.EqualTolerance = equal
        dim.OverTolerance = plus
        dim.UnderTolerance = -minus
        dim.ArbitraryTolerances = True
        dim.FormatSpecOverTolerance = over
        dim.FormatSpecUnderTolerance = under
    count = f"{a['count']}X " if a.get("count", 1) > 1 else ""
    fit = f" {a['fit']}" if a.get("fit") else ""
    env = f" {pmi.ENVELOPE}" if a.get("envelope") else ""
    if count or fit or env:
        dim.FormatSpec = count + ("⌀" if dtype == "Diameter" or a["dim_type"] == "diameter" else "") + "%.3w" + fit + env
    try:
        dim.addProperty("App::PropertyString", "NX_Pmi", "NX", "The PMI this dimension was inherited from")
        dim.NX_Pmi = o.Name
    except Exception:
        pass
    place_dimension(view, page, dim, dtype, [view.getEdgeByIndex(int(n[4:])) for _, n in refs_2d])
    return dim


def _unscaled(obj):
    """Sheet-sized: a page at 1:25 must not shrink a note or a symbol (its size is paper, not model)."""
    if "ScaleType" in obj.PropertiesList:
        obj.ScaleType = "Custom"
        obj.Scale = 1.0


def view_box(view):
    """(left, right, bottom, top) of a view's visible edges on the sheet (mm)."""
    from .gdt_ui import view_origin
    vx, vy, s = view_origin(view)
    bb = None
    for _, e in _view_edges(view):
        bb = e.BoundBox if bb is None else bb.united(e.BoundBox)
    if bb is None:
        return vx, vx, vy, vy
    return vx + bb.XMin * s, vx + bb.XMax * s, vy + bb.YMin * s, vy + bb.YMax * s


NOTE_TEXT = 3.5             # mm, the note's lettering on the sheet


def inherit_symbol(view, page, o, a):
    """A datum target / surface texture / weld / edge condition on the sheet: its symbol, placed
    beside the view (stacked with the other inherited symbols), at paper size."""
    from . import gdt_ui
    svg, w, h = label_svg(o)
    left, right, bottom, top = view_box(view)
    others = [v for v in page.Views if v.isDerivedFrom("TechDraw::DrawViewSymbol")
              and getattr(v, "NX_Pmi", "") and getattr(v, "NX_View", "") == view.Name]
    sym = gdt_ui.add_symbol(page, o.PMIType.replace(" ", ""), svg,
                            right + 12.0 + w / 2, top - h / 2 - 14.0 * len(others))
    _unscaled(sym)
    return sym


def inherit_note(view, page, o, a):
    """A PMI note as a note on the sheet, above the view's top left corner (NX puts it where the model view had
    it; a drafter moves it), stacked above the view's other inherited notes."""
    doc = view.Document
    lines = a.get("text", "").split("\n")
    note = doc.addObject("TechDraw::DrawViewAnnotation", "Note")
    page.addView(note)
    _unscaled(note)
    note.Text = lines
    note.TextSize = NOTE_TEXT
    left, _, _, top = view_box(view)
    others = [v for v in page.Views if v is not note and v.isDerivedFrom("TechDraw::DrawViewAnnotation")
              and getattr(v, "NX_Pmi", "") and getattr(v, "NX_View", "") == view.Name]
    w = max(len(t) for t in lines) * NOTE_TEXT * 0.6
    h = len(lines) * NOTE_TEXT * 1.4
    note.X = left + w / 2
    note.Y = top + 8.0 + h / 2 + sum(len(v.Text) * NOTE_TEXT * 1.4 + 3.0 for v in others)
    return note


def centerline_svg(length, width=0.25):
    """A horizontal centerline length mm long: long dash, gap, short dash (ISO 128-2 type 04)."""
    h = 1.0
    body = (f'<line x1="0" y1="{h / 2}" x2="{length:.3f}" y2="{h / 2}" stroke="black" stroke-width="{width}" '
            f'stroke-dasharray="8,1.5,1,1.5"/>')
    return gdt._svg(length, h, body)


def inherit_centerline(view, page, o, a):
    """A PMI centerline on the sheet: its axis, through the view's projection, as a dash-dot line; None when the
    axis points at the viewer (the circle's center mark shows it then)."""
    import math
    from . import gdt_ui
    p, q = App.Vector(*a["start"]), App.Vector(*a["end"])
    ax = q - p
    d = App.Vector(view.Direction).normalize()
    if ax.Length < 1e-9 or abs(App.Vector(ax).normalize().dot(d)) > 0.999:
        return None
    (x1, y1), (x2, y2) = project(view, p), project(view, q)
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    sym = gdt_ui.add_symbol(page, "Centerline", centerline_svg(length), (x1 + x2) / 2, (y1 + y2) / 2)
    _unscaled(sym)
    sym.Rotation = math.degrees(math.atan2(y2 - y1, x2 - x1))
    gdt_ui.tag(sym, kind="centerline", ends=f"({x1:.3f}, {y1:.3f}) to ({x2:.3f}, {y2:.3f})")
    return sym


def place_dimension(view, page, dim, dtype, edges):
    """Move an inherited dimension outside its view, as a drafter drags it: vertical ones to the right,
    horizontal ones below, diameters out at an angle, each further out than the ones before."""
    s = float(view.Scale)
    bb = None
    for _, e in _view_edges(view):
        bb = e.BoundBox if bb is None else bb.united(e.BoundBox)
    if bb is None:
        return
    mine = [v for v in page.Views if v is not dim and v.isDerivedFrom("TechDraw::DrawViewDimension")
            and getattr(v, "NX_Pmi", "") and v.References2D and v.References2D[0][0] is view]
    same = sum(1 for v in mine if v.Type == dtype)
    pts = [p.Point for e in edges for p in e.Vertexes]
    if dtype == "DistanceY":
        dim.X = (bb.XMax * s) + 10.0 + 9.0 * same
        dim.Y = sum(p.y for p in pts) / len(pts) * s
    elif dtype == "DistanceX":
        dim.Y = (bb.YMin * s) - 10.0 - 9.0 * same
        dim.X = sum(p.x for p in pts) / len(pts) * s
    else:
        import math
        ang = math.radians(40.0 + 28.0 * same)
        R = max(bb.XMax, bb.YMax) * s + 8.0 + 4.0 * same
        dim.X, dim.Y = R * math.cos(ang), R * math.sin(ang)


def edge_scale(view):
    """Factor from model mm to the view's edge coordinates. TechDraw's getEdgeByIndex returns the
    projected edges unscaled (measured, FreeCAD 1.1.4: circles of a 2:1 view report the model's radii);
    the view's Scale applies only on the way to the sheet."""
    return 1.0


def _centre(view, e):
    m = (e.Vertexes[0].Point + e.Vertexes[-1].Point) * 0.5
    from .gdt_ui import view_origin
    vx, vy, s = view_origin(view)
    return vx + m.x * s, vy + m.y * s


def _d(p, q):
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5


def _parallel_gap(e, f):
    """Distance between two parallel straight edges (None if not parallel)."""
    try:
        if len(e.Vertexes) < 2 or len(f.Vertexes) < 2:
            return None
        u = e.Vertexes[-1].Point - e.Vertexes[0].Point
        v = f.Vertexes[-1].Point - f.Vertexes[0].Point
        if u.Length < 1e-9 or v.Length < 1e-9:
            return None
        u.normalize()
        v.normalize()
        if abs(abs(u.dot(v)) - 1) > 1e-6:
            return None
        w = f.Vertexes[0].Point - e.Vertexes[0].Point
        return (w - u * w.dot(u)).Length
    except Exception:
        return None


# ------------------------------------------------------------------ commands
def _part_document():
    doc = App.ActiveDocument
    return doc is not None and not Gui.Control.activeDialog()


class PMICommand:
    def __init__(self, panel, menu, tip, icon):
        self.panel, self.menu, self.tip, self.icon = panel, menu, tip, icon

    def GetResources(self):
        return {"MenuText": self.menu, "ToolTip": self.tip, "Pixmap": config.resource("icons", self.icon)}

    def IsActive(self):
        return _part_document()

    def Activated(self):
        Gui.Control.showDialog(self.panel())


class TolerancingPanel:
    """The part's tolerancing standard and general tolerance note (a drawing's title block entries)."""

    def __init__(self):
        self.doc = App.ActiveDocument
        std, general = settings(self.doc)
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Tolerancing")
        lay = QtWidgets.QFormLayout(self.form)
        self.standard = QtWidgets.QComboBox()
        self.standard.setObjectName("standard")
        self.standard.addItems(["ISO GPS", "ASME Y14.5"])
        self.standard.setCurrentIndex(0 if std == "ISO" else 1)
        self.general = QtWidgets.QComboBox()
        self.general.setObjectName("generalTolerance")
        self.general.setEditable(True)
        self.general.addItems(["", "ISO 2768-fH", "ISO 2768-mK", "ISO 2768-cL", "ISO 2768-mK-E"])
        self.general.setCurrentText(general or "")
        lay.addRow("Standard", self.standard)
        lay.addRow("General tolerances", self.general)
        help_ = QtWidgets.QLabel("ISO GPS: a size controls local sizes only (ISO 8015 independency); a fit needs the "
                                 "envelope Ⓔ. ISO 2768-mK: medium linear and angular tolerances, class K geometrical "
                                 "tolerances; -E puts every feature of size in its envelope.")
        help_.setWordWrap(True)
        lay.addRow(help_)

    def accept(self):
        g = self.general.currentText().strip()
        if g and iso.parse_general(g) is None:
            QtWidgets.QMessageBox.information(self.form, "Tolerancing", f"'{g}' is not an ISO 2768 note "
                                              "(e.g. ISO 2768-mK).")
            return False
        self.doc.openTransaction("Tolerancing")
        f = folder(self.doc)
        f.Standard = self.standard.currentText()
        f.GeneralTolerance = g
        for o in all_pmi(self.doc):
            o.touch()
        self.doc.recompute()
        self.doc.commitTransaction()
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class Tolerancing:
    def GetResources(self):
        return {"MenuText": "Tolerancing",
                "ToolTip": "The part's tolerancing standard (ISO GPS or ASME Y14.5) and general tolerances "
                           "(ISO 2768), as a drawing's title block states them",
                "Pixmap": config.resource("icons", "tolerancing.svg")}

    def IsActive(self):
        return _part_document()

    def Activated(self):
        Gui.Control.showDialog(TolerancingPanel())


class InspectionPlan:
    def GetResources(self):
        return {"MenuText": "Inspection Plan",
                "ToolTip": "Number the PMI characteristics (balloons) and list them with their limits and how to "
                           "measure them, the functional gauge sizes (virtual condition, datums at MMB) and the "
                           "ASME Y14.5 checks",
                "Pixmap": config.resource("icons", "inspection_plan.svg")}

    def IsActive(self):
        return App.ActiveDocument is not None and bool(all_pmi(App.ActiveDocument))

    def Activated(self):
        from .commands import show_information
        doc = App.ActiveDocument
        doc.openTransaction("Inspection Plan")
        text = plan_text(doc)
        doc.commitTransaction()
        show_information(text)


def export_step(doc, path):
    """STEP AP242 of the part's solids with its semantic PMI; returns the report text."""
    from . import ap242, package_ui
    objs = package_ui.solids(doc)
    if not objs:
        raise ValueError("the part has no solid to export")
    done = package_ui.export_step_pmi(doc, objs, path)
    if done is None:
        why = "this FreeCAD has no pythonocc (OCCT's AP242 PMI writer)" if not ap242.available() else \
            "the part has no PMI"
        schema = package_ui.export_step(objs, path)
        text = f"{path}\nSTEP {schema} without PMI: {why}."
    else:
        schema, summary, problems = done
        text = f"{path}\nSTEP AP242 with semantic PMI: {summary}"
        if problems:
            text += "\n\nNot written:\n" + "\n".join("  " + p for p in problems)
    try:
        back = ap242.read_back(path) if done else None
    except Exception:
        back = None
    if back:
        text += (f"\n\nRead back by OpenCASCADE: {back['datums']} datum references, {back['dimensions']} "
                 f"dimensions, {back['geometric_tolerances']} geometric tolerances")
    last.update(path=path, text=text, read_back=back)
    return text


last = {}


def import_step(path, doc=None):
    """A STEP AP242 file's parts and its semantic PMI as NXStyle PMI on their faces (the MBD direction
    back: another CAD system's PMI, or NXStyle's own, becomes PMI here). Returns (objects, PMI, problems)."""
    import Part
    from . import ap242, pmi_draw
    doc = doc or App.ActiveDocument or App.newDocument()
    data = ap242.read(path)
    parts = []
    for name, shape in data["shapes"]:
        o = doc.addObject("Part::Feature", "Imported")
        o.Shape = Part.__fromPythonOCC__(shape)
        o.Label = name
        parts.append(o)
    doc.recompute()
    made, problems = [], list(data["problems"])
    with pmi_draw.hold(doc):                  # arranged once, when all of it is there
        for rec in data["records"]:
            kind, values = ap242.pmi_values(rec)
            if kind is None:
                problems.append(values)
                continue
            faces = rec.get("faces", []) + rec.get("faces2", [])
            if not faces:
                problems.append(f"{kind} {values}: not attached to a face")
                continue
            picks = [(parts[n], sub) for n, sub in faces]
            if kind == "Dimension" and values["DimensionType"] == "Distance" and len(picks) < 2:
                problems.append(f"distance {rec.get('nominal')}: needs two faces, the file gives {len(picks)}")
                continue
            try:
                made.append(create(kind, picks, doc, **values))
            except Exception as e:
                problems.append(f"{kind} {values}: {e}")
    doc.recompute()
    last.update(imported=[p.Label for p in made], import_problems=problems)
    return parts, made, problems


class StepPanel:
    """File > Export > STEP with PMI: the model and its PMI as data (ISO 10303-242)."""

    def __init__(self):
        import os
        self.doc = App.ActiveDocument
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("STEP AP242 with PMI")
        lay = QtWidgets.QFormLayout(self.form)
        base = os.path.splitext(self.doc.FileName)[0] if self.doc.FileName else \
            os.path.join(os.path.expanduser("~"), self.doc.Label)
        self.path = QtWidgets.QLineEdit(base + ".step")
        self.path.setObjectName("stepFile")
        browse = QtWidgets.QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.path)
        row.addWidget(browse)
        lay.addRow("File", row)
        n = len(all_pmi(self.doc))
        info = QtWidgets.QLabel(f"{n} PMI object(s): datums, dimensions with their tolerances and ISO 286 classes, "
                                "and feature control frames are written as semantic PMI that CAM, CMM and other CAD "
                                "systems read.")
        info.setWordWrap(True)
        lay.addRow(info)

    def browse(self):
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self.form, "STEP with PMI", self.path.text(),
                                                     "STEP (*.step *.stp)")
        if p:
            self.path.setText(p)

    def accept(self):
        from .commands import show_information
        try:
            text = export_step(self.doc, self.path.text().strip())
        except Exception as e:
            QtWidgets.QMessageBox.warning(self.form, "STEP with PMI", str(e))
            return False
        Gui.Control.closeDialog()
        show_information(text)
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ImportStep:
    def GetResources(self):
        return {"MenuText": "Import STEP with PMI",
                "ToolTip": "Open a STEP AP242 file's parts and its semantic PMI (datums, dimensions with their "
                           "tolerances and ISO 286 classes, feature control frames) as PMI on their faces",
                "Pixmap": config.resource("icons", "import_step_pmi.svg")}

    def IsActive(self):
        return not Gui.Control.activeDialog()

    def Activated(self):
        Gui.Control.showDialog(ImportPanel())


class ImportPanel:
    """File > Import > STEP with PMI: another system's (or NXStyle's) AP242 part with its PMI as data."""

    def __init__(self):
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Import STEP with PMI")
        lay = QtWidgets.QFormLayout(self.form)
        self.path = QtWidgets.QLineEdit()
        self.path.setObjectName("stepFile")
        browse = QtWidgets.QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.path)
        row.addWidget(browse)
        lay.addRow("File", row)
        info = QtWidgets.QLabel("The parts come in as solids; datums, dimensions with their tolerances and ISO 286 "
                                "classes, and feature control frames become PMI on their faces. Into the open part, "
                                "or a new one.")
        info.setWordWrap(True)
        lay.addRow(info)

    def browse(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self.form, "Import STEP with PMI", self.path.text(),
                                                     "STEP (*.step *.stp)")
        if p:
            self.path.setText(p)

    def accept(self):
        import os
        from .commands import show_information
        path = self.path.text().strip()
        if not os.path.isfile(path):
            QtWidgets.QMessageBox.information(self.form, "Import STEP with PMI", f"No file {path!r}.")
            return False
        try:
            text = import_report(path)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self.form, "Import STEP with PMI", str(e))
            return False
        Gui.Control.closeDialog()
        Gui.SendMsgToActiveView("ViewFit")
        show_information(text)
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


def import_report(path, doc=None):
    """Import path (import_step) and describe what came in, for the Information window."""
    doc = doc or App.ActiveDocument or App.newDocument()
    doc.openTransaction("Import STEP with PMI")
    parts, made, problems = import_step(path, doc)
    doc.commitTransaction()
    text = (f"{path}\n{len(parts)} part(s): {', '.join(p.Label for p in parts)}\n{len(made)} PMI:\n"
            + "\n".join(f"  {p.PMIType}: {p.Callout}" for p in made))
    if problems:
        text += "\n\nNot imported:\n" + "\n".join("  " + p for p in problems)
    last.update(import_text=text)
    return text


class ExportStep:
    def GetResources(self):
        return {"MenuText": "STEP with PMI",
                "ToolTip": "Export the part as STEP AP242 with its semantic PMI (datums, dimensions, fits, "
                           "feature control frames), the way NX exports PMI to STEP",
                "Pixmap": config.resource("icons", "step_pmi.svg")}

    def IsActive(self):
        return _part_document() and bool(all_pmi(App.ActiveDocument))

    def Activated(self):
        Gui.Control.showDialog(StepPanel())


def selected_pmi():
    return [o for o in Gui.Selection.getSelection() if isinstance(getattr(o, "Proxy", None), PMIFeature)]


def display_in_views(objs, views):
    """NX's Display > in Views: show objs in exactly these model views (an empty list: in all views).
    A PMI whose annotation plane changed with that gets an automatic place in the new one."""
    doc = objs[0].Document
    turned = []
    for o in objs:
        before = view_of(o)
        o.Views = list(views)
        if view_of(o) != before:
            turned.append(o)
    arrange_labels(doc, turned)
    doc.recompute()
    return apply_visibility(doc)


class DisplayInViewsPanel:
    """Which model views the selected PMI are displayed in (NX: RMB > Display > in Views)."""

    def __init__(self, objs):
        self.objs = objs
        self.doc = objs[0].Document
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Display in Views")
        lay = QtWidgets.QVBoxLayout(self.form)
        lay.addWidget(QtWidgets.QLabel(f"{len(objs)} PMI: " + ", ".join(o.Label for o in objs[:4])
                                       + (" …" if len(objs) > 4 else "")))
        current = {v.Name for o in objs for v in (o.Views or [])}
        everywhere = all(not o.Views for o in objs)
        self.all = QtWidgets.QCheckBox("All views")
        self.all.setObjectName("allViews")
        self.all.setChecked(everywhere)
        lay.addWidget(self.all)
        self.boxes = {}
        for v in model_views(self.doc):
            b = QtWidgets.QCheckBox(v.Label)
            b.setObjectName(f"view_{v.Label}")
            b.setChecked(v.Name in current)
            b.setEnabled(not everywhere)
            lay.addWidget(b)
            self.boxes[v.Name] = (b, v)
        self.all.toggled.connect(lambda on: [b.setEnabled(not on) for b, _ in self.boxes.values()])
        note = QtWidgets.QLabel("A PMI shows when its view is the work view (double-click a view in the Part "
                                "Navigator). Tick several views to copy it, one to move it.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch()

    def accept(self):
        views = [] if self.all.isChecked() else [v for b, v in self.boxes.values() if b.isChecked()]
        if not self.all.isChecked() and not views:
            QtWidgets.QMessageBox.information(self.form, "Display in Views", "Tick at least one view, or All views.")
            return False
        self.doc.openTransaction("Display in Views")
        display_in_views(self.objs, views)
        self.doc.commitTransaction()
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class DisplayInViews:
    def GetResources(self):
        return {"MenuText": "Display in Views",
                "ToolTip": "Show the selected PMI in other model views, move it to one, or show it in all views "
                           "(NX: Display > in Views)",
                "Pixmap": config.resource("icons", "display_in_views.svg")}

    def IsActive(self):
        return bool(selected_pmi()) and not Gui.Control.activeDialog()

    def Activated(self):
        objs = selected_pmi()
        folder(objs[0].Document)
        Gui.Control.showDialog(DisplayInViewsPanel(objs))


class NewModelView:
    def GetResources(self):
        return {"MenuText": "New Model View",
                "ToolTip": "Save the current view direction as a model view and make it the work view; rename it "
                           "in the Part Navigator",
                "Pixmap": config.resource("icons", "new_model_view.svg")}

    def IsActive(self):
        return _part_document() and Gui.ActiveDocument is not None and \
            hasattr(Gui.ActiveDocument.ActiveView, "getCameraOrientation")

    def Activated(self):
        doc = App.ActiveDocument
        rot = Gui.ActiveDocument.ActiveView.getCameraOrientation()
        d, u = rot.multVec(App.Vector(0, 0, -1)), rot.multVec(App.Vector(0, 1, 0))
        doc.openTransaction("New Model View")
        folder(doc)
        n = 1 + sum(1 for v in model_views(doc) if v.Label.startswith("Model View "))
        v = make_view(doc, f"Model View {n}", tuple(d), tuple(u))
        activate(v)
        doc.commitTransaction()


class ShowAllPMI:
    def GetResources(self):
        return {"MenuText": "Show All PMI",
                "ToolTip": "No work view: every PMI shows, whichever views it belongs to",
                "Pixmap": config.resource("icons", "show_all_pmi.svg")}

    def IsActive(self):
        return App.ActiveDocument is not None and work_view(App.ActiveDocument) is not None

    def Activated(self):
        show_all(App.ActiveDocument)


class MoveLabel:
    """PMI > Move Label: click (and drag) where the selected PMI's label goes."""
    def GetResources(self):
        return {"MenuText": "Move Label",
                "ToolTip": "Place the selected PMI label at a click in its annotation plane; drag to move it",
                "Pixmap": config.resource("icons", "pmi_move_label.svg")}

    def IsActive(self):
        return bool(selected_pmi()) and not Gui.Control.activeDialog()

    def Activated(self):
        start_placement(selected_pmi()[0])


class ArrangeLabels:
    """PMI > Arrange Labels: the automatic layout, for the selected PMI or for all of them."""
    def GetResources(self):
        return {"MenuText": "Arrange Labels",
                "ToolTip": "Lay the selected PMI labels (none selected: all of them) out round the part: clear of it and "
                           "of each other, leaders that do not cross, a feature's frames and datum under its size",
                "Pixmap": config.resource("icons", "pmi_arrange_labels.svg")}

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog() and bool(all_pmi(App.ActiveDocument))

    def Activated(self):
        doc = App.ActiveDocument
        doc.openTransaction("Arrange PMI Labels")
        arrange_labels(doc, selected_pmi() or None)
        doc.commitTransaction()


class InheritPMI:
    def GetResources(self):
        return {"MenuText": "Inherit PMI",
                "ToolTip": "Put the model's PMI on the selected drawing view: dimensions with their tolerances, "
                           "feature control frames and datum feature symbols",
                "Pixmap": config.resource("icons", "inherit_pmi.svg")}

    @staticmethod
    def _view():
        for o in Gui.Selection.getSelection():
            if o.isDerivedFrom("TechDraw::DrawViewPart"):
                return o
        return None

    def IsActive(self):
        return self._view() is not None

    def Activated(self):
        view = self._view()
        doc = view.Document
        doc.openTransaction("Inherit PMI")
        objs, how = pmi_for_view(view)
        made, skipped = inherit(view, objs)
        doc.commitTransaction()
        last_inherit_how[view.Name] = how
        msg = f"Inherit PMI ({how}): {len(made)} annotation(s) on {view.Label}"
        for label, why in skipped:
            msg += f"\n  {label}: not placed ({why})"
        App.Console.PrintMessage(msg + "\n")


COMMANDS = {
    "NXStyle_PMIRapidDimension": PMICommand(DimensionPanel, "Rapid Dimension",
                                            "PMI: a dimension on the model. Select a cylinder (diameter) or two "
                                            "faces (distance) first; it is measured from the model and keeps up "
                                            "with design changes", "pmi_dimension.svg"),
    "NXStyle_PMILinearDimension": PMICommand(LinearPanel, "Linear",
                                             "PMI: a distance between the two selected faces, measured from the model",
                                             "pmi_dimension.svg"),
    "NXStyle_PMIRadialDimension": PMICommand(RadialPanel, "Radial",
                                             "PMI: the diameter (or radius) of the selected cylinder or circular "
                                             "edge, measured from the model", "pmi_radial.svg"),
    "NXStyle_PMINote": PMICommand(NotePanel, "Note", "PMI: a note with a leader to the selected face",
                                  "pmi_note.svg"),
    "NXStyle_PMIAngularDimension": PMICommand(AngularPanel, "Angular",
                                              "PMI: the angle between the two selected faces or edges, "
                                              "measured from the model", "pmi_angular.svg"),
    "NXStyle_PMICoordinateDimension": PMICommand(CoordinatePanel, "Coordinate",
                                                 "PMI: a feature's coordinate along an axis from an origin, "
                                                 "measured from the model", "pmi_coordinate.svg"),
    "NXStyle_PMIDatumTarget": PMICommand(DatumTargetPanel, "Datum Target",
                                         "PMI: a point, line or area datum target (A1, A2, ...) on the "
                                         "selected face, fixed or movable", "datum_target.svg"),
    "NXStyle_PMISurfaceTexture": PMICommand(SurfaceTexturePanel, "Surface Texture",
                                            "PMI: surface texture (Ra/Rz, lay, process) on the selected face",
                                            "surface_texture.svg"),
    "NXStyle_PMIWeld": PMICommand(WeldPanel, "Weld",
                                  "PMI: a weld symbol (type, size, length-pitch, contour) on the selected edge",
                                  "weld.svg"),
    "NXStyle_PMIEdgeCondition": PMICommand(EdgeConditionPanel, "Edge Condition",
                                           "PMI: the condition of the selected edge (broken, chamfer, "
                                           "rounded, burr-free) with its size range", "edge_condition.svg"),
    "NXStyle_PMIMoveLabel": MoveLabel(),
    "NXStyle_PMIArrangeLabels": ArrangeLabels(),
    "NXStyle_PMICenterline": PMICommand(CenterlinePanel, "Centerline",
                                        "PMI: the centerline of the selected cylindrical face", "pmi_centerline.svg"),
    "NXStyle_PMIFeatureControlFrame": PMICommand(FramePanel, "Feature Control Frame",
                                                 "PMI: a feature control frame on the selected face",
                                                 "feature_control_frame.svg"),
    "NXStyle_PMIDatumFeatureSymbol": PMICommand(DatumPanel, "Datum Feature Symbol",
                                                "PMI: a datum feature symbol on the selected face",
                                                "datum_feature_symbol.svg"),
    "NXStyle_PMIInspectionPlan": InspectionPlan(),
    "NXStyle_PMITolerancing": Tolerancing(),
    "NXStyle_InheritPMI": InheritPMI(),
    "NXStyle_PMIExportSTEP": ExportStep(),
    "NXStyle_PMIImportSTEP": ImportStep(),
    "NXStyle_PMIDisplayInViews": DisplayInViews(),
    "NXStyle_PMINewModelView": NewModelView(),
    "NXStyle_PMIShowAll": ShowAllPMI(),
}
