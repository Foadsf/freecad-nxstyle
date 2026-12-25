# SPDX-License-Identifier: LGPL-2.1-or-later
"""What NX's Pattern Feature and Mirror commands decide, without FreeCAD.

NX has one Pattern Feature dialog (Layout: Linear / Circular here) and a Mirror dialog whose
mode is Feature or Body (gap analysis §3: separate Linear/Circular buttons and select-first
Mirror were the divergence). This module holds both parameter sets, their validation, and the
mapping onto the host features that do the work, so it is testable headless against stand-ins:

- Linear   -> PartDesign::LinearPattern (Originals, Direction, Reversed, Length/Offset,
  Occurrences, Mode; with Use Direction 2 also Direction2, Reversed2, Length2, Occurrences2, Mode2)
- Circular -> PartDesign::PolarPattern (Originals, Axis, Reversed, Angle/Offset,
  Occurrences, Mode)
- Mirror Feature -> PartDesign::Mirrored (Originals, MirrorPlane), inside the Body timeline
- Body in place  -> PartDesign::Mirrored with TransformMode 'Whole shape': the body and its mirror are one solid
- Mirror Body    -> Part::Mirroring (Source, Normal, Base), a sheet/solid mirror outside the
  Body timeline; that limitation is named in the dialog, not hidden.

Spacing semantics differ across FreeCAD versions: newer hosts carry a Mode enum
('Overall length'/'Offset', 'Overall angle'/'Offset angle') with an Offset property for the
pitch; older hosts have only Length/Angle, which are overall. The mapping probes the running
host's enumerations and picks the first candidate it accepts. On a host with no Mode, a pitch
is converted to the equivalent overall value (pitch x (count-1)) exactly. On a host whose Mode
enum accepts none of the candidates, Mode is reported skipped (feature_core.apply_props) and
the overall value is still written as the best available approximation -- never silently.

Honesty rules, from the parity programme: an NX option with no host equivalent is not offered
(NOT_OFFERED / MIRROR_NOT_OFFERED, shown in the dialogs), never a dead control. Exact NX field
order/naming beyond the gap analysis sources is low-confidence and follows the conventions of
the existing NXStyle dialogs.
"""

import math

from . import feature_core as fc

LAYOUTS = [
    ("linear", "Linear"),
    ("circular", "Circular"),
]
LAYOUT_LABELS = dict(LAYOUTS)
FEATURE_TYPES = {"linear": "PartDesign::LinearPattern", "circular": "PartDesign::PolarPattern"}

SPACING_MODES = [
    ("overall", "Overall Length"),
    ("pitch", "Pitch"),
]
ANGLE_MODES = [
    ("total", "Total Angle"),
    ("pitch", "Pitch Angle"),
]

MIRROR_MODES = [
    ("feature", "Feature"),
    ("body", "Body"),
    ("united", "Body in Place (united)"),
]
MIRROR_FEATURE_TYPES = {"feature": "PartDesign::Mirrored", "body": "Part::Mirroring",
                        "united": "PartDesign::Mirrored"}

NOT_OFFERED = [
    ("Polygon / General / Curve layouts",
     "PartDesign patterns repeat along one direction or about one axis only"),
    ("instance suppression",
     "PartDesign has no per-instance suppression; every occurrence is built"),
    ("pattern body / geometry",
     "Pattern Feature patterns features in one Body; use Mirror Body for a whole body"),
    ("clocking / orientation control",
     "instances keep the original's orientation; PartDesign offers no clocking angle"),
]

MIRROR_NOT_OFFERED = [
    ("mirror geometry / face set",
     "Mirror takes whole features, or a whole body; a face set has no host equivalent"),
    ("associative mirror body in the Body timeline",
     "Mirror Body is a Part::Mirroring outside the Body timeline: it does not fuse with, "
     "or become the tip of, the source Body; Body in Place does, as one feature of that Body"),
    ("multiple mirror planes in one feature",
     "one plane per Mirror; mirror the mirror for a second plane"),
]

PATTERN_DEFAULTS = {
    "layout": "linear",
    "count": 3,                   # occurrences, original included (NX Count / host Occurrences)
    "spacing_mode": "overall",    # linear: overall length vs pitch
    "length": 50.0,               # overall length, first to last instance
    "pitch": 25.0,                # instance-to-instance spacing
    "angle_mode": "total",        # circular: total angle vs pitch angle
    "angle": 360.0,               # total angle covered
    "angle_pitch": 90.0,          # instance-to-instance angle
    "reversed": False,
    "second": False,              # linear: Use Direction 2 (a rectangular grid)
    "count2": 2,
    "spacing_mode2": "overall",
    "length2": 50.0,
    "pitch2": 25.0,
    "reversed2": False,
    "preview": True,
}

MIRROR_DEFAULTS = {
    "mode": "feature",
    "normal": (0.0, 0.0, 1.0),    # Body mode plane, carried when no plane pick exists (edit)
    "base": (0.0, 0.0, 0.0),
    "preview": True,
}

# Host Mode enum candidates, in preference order. Evidence in this tree (parametric_fc):
# LinearPattern Mode 'Overall length' / 'Offset' with Offset; PolarPattern 'Overall angle' /
# 'Offset angle' with Offset. The other spellings are probed, never assumed: a host that
# accepts none of them gets the refusal reported.
_LINEAR_MODE = {"overall": ("Extent", "Overall length", "Overall Length", "Overall"),
                "pitch": ("Offset", "Spacing", "Pitch", "Offset length", "Offset Length")}
_POLAR_MODE = {"total": ("Extent", "Overall angle", "Overall Angle", "Overall"),
               "pitch": ("Offset angle", "Offset Angle", "Offset", "Spacing", "Pitch")}


def merged(params=None, remembered=None):
    """Pattern defaults <- remembered <- params, known keys only."""
    return fc.merged(PATTERN_DEFAULTS, params, remembered)


def mirror_merged(params=None, remembered=None):
    return fc.merged(MIRROR_DEFAULTS, params, remembered)


def _count(problems, params, key="count", name="Count"):
    v = params.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
            or int(v) != v or v < 2:
        problems.append(f"{name} must be a whole number of at least 2 (the original included)")
        return None
    return int(v)


def validate(params):
    """Problems with a Pattern parameter set, in dialog order; empty when it can build."""
    p = merged(params)
    problems = []
    if p["layout"] not in LAYOUT_LABELS:
        problems.append(f"unknown pattern layout {p['layout']!r}")
    count = _count(problems, p)
    if p["layout"] == "linear":
        if p["spacing_mode"] not in dict(SPACING_MODES):
            problems.append(f"unknown spacing mode {p['spacing_mode']!r}")
        elif p["spacing_mode"] == "overall":
            fc.positive(problems, p, "length", "Overall Length")
        else:
            fc.positive(problems, p, "pitch", "Pitch")
        if p["second"]:
            _count(problems, p, "count2", "Direction 2 Count")
            if p["spacing_mode2"] not in dict(SPACING_MODES):
                problems.append(f"unknown spacing mode {p['spacing_mode2']!r}")
            elif p["spacing_mode2"] == "overall":
                fc.positive(problems, p, "length2", "Direction 2 Overall Length")
            else:
                fc.positive(problems, p, "pitch2", "Direction 2 Pitch")
    elif p["layout"] == "circular":
        if p["angle_mode"] not in dict(ANGLE_MODES):
            problems.append(f"unknown angle mode {p['angle_mode']!r}")
        elif p["angle_mode"] == "total":
            fc.angle_between(problems, p, "angle", "Total Angle", 0, 360, inclusive_hi=True)
        else:
            pitch = fc.angle_between(problems, p, "angle_pitch", "Pitch Angle", 0, 360)
            if pitch is not None and count is not None and pitch * (count - 1) >= 360:
                problems.append("Pitch Angle x (Count - 1) must be less than 360 degrees, "
                                "or the last instance lands on the original")
    return problems


def _vec3(value):
    try:
        x, y, z = (fc.num(value[0]), fc.num(value[1]), fc.num(value[2]))
    except (TypeError, IndexError, KeyError):
        x = fc.num(getattr(value, "x", None))
        y = fc.num(getattr(value, "y", None))
        z = fc.num(getattr(value, "z", None))
    if None in (x, y, z) or not all(math.isfinite(v) for v in (x, y, z)):
        return None
    return (x, y, z)


def validate_mirror(params):
    """Problems with a Mirror parameter set; empty when it can build."""
    p = mirror_merged(params)
    problems = []
    if p["mode"] not in dict(MIRROR_MODES):
        problems.append(f"unknown mirror mode {p['mode']!r}")
    elif p["mode"] == "body":
        normal = _vec3(p.get("normal"))
        if normal is None or not any(normal):
            problems.append("Mirror Body needs a plane: pick a face or datum plane")
        if _vec3(p.get("base")) is None:
            problems.append("Mirror Body plane position is not a point")
    return problems


def _mode_value(feature, candidates):
    """The Mode enum value this host accepts from candidates, or None when it accepts none.

    A host with no Mode property at all also returns None; the caller tells the two apart by
    whether Mode is in PropertiesList (no Mode: convert pitch to overall; unknown Mode enum:
    report it skipped).
    """
    allowed = fc.enumerations(feature, "Mode")
    if allowed is None:
        return candidates[0]        # no enumeration surface: try the evidence-backed spelling
    for candidate in candidates:
        if candidate in allowed:
            return candidate
    return None


def _spacing_pairs(feature, mode_key, candidates, overall_prop, overall_value, pitch_value):
    """[(property, value)] for one spacing/angle extent, honouring the host's Mode enum."""
    props = set(getattr(feature, "PropertiesList", []) or [])
    if props and "Mode" not in props:
        # Older host: Length/Angle are overall, so a pitch converts exactly.
        return [(overall_prop, overall_value)]
    value = _mode_value(feature, candidates[mode_key])
    if value is None:
        # Unknown enum: write the first candidate so apply_props reports the refusal with the
        # host's actual values, and still write the overall extent as the best approximation.
        return [("Mode", candidates[mode_key][0]), (overall_prop, overall_value)]
    if mode_key == "pitch":
        return [("Mode", value), ("Offset", pitch_value)]
    return [("Mode", value), (overall_prop, overall_value)]


def _second_direction(feature, p, link):
    """[(property, value)] for Direction 2, or for its absence. Always written as an overall length: FreeCAD 1.1.4
    builds 3 x 3 instead of 3 x 4 when Mode2 is 'Spacing' (measured); pitch x (count - 1) is the same grid."""
    if not p["second"]:
        if "Occurrences2" not in (getattr(feature, "PropertiesList", []) or []):
            return []                                   # a host with one direction has nothing to switch off
        return [("Direction2", None), ("Occurrences2", 1)]
    count = int(p["count2"])
    overall = float(p["length2"]) if p["spacing_mode2"] == "overall" else float(p["pitch2"]) * (count - 1)
    pairs = [("Direction2", link)] if link is not None else []
    pairs += [("Reversed2", bool(p["reversed2"])), ("Occurrences2", count)]
    allowed = fc.enumerations(feature, "Mode2")
    mode = next((c for c in _LINEAR_MODE["overall"] if c in allowed), None) if allowed else None
    return pairs + ([("Mode2", mode)] if mode else []) + [("Length2", overall)]


def apply_pattern(feature, params, originals=None, direction_link=None, direction2_link=None):
    """Write Pattern params onto a LinearPattern/PolarPattern-like feature.

    originals: the feature objects to repeat (Originals). direction_link: the
    (object, [sub-names]) link for Direction (linear) or Axis (circular), or None to leave
    the feature's current reference alone; direction2_link is the same for Direction 2, used only
    with params["second"]. Returns [(property, reason)] unhonoured.
    """
    p = merged(params)
    count = int(p["count"])
    pairs = []
    if originals is not None:
        pairs.append(("Originals", list(originals)))
    if direction_link is not None:
        pairs.append(("Direction" if p["layout"] == "linear" else "Axis", direction_link))
    # NX angular direction follows the right-hand rule (positive pitch angle
    # copies counter-clockwise about the axis); host PolarPattern with
    # Reversed=False does the same about the Body Z axis (measured on
    # FreeCAD 1.1.4: boss at +X, pitch 90 -> copy at +Y), so both layouts
    # map Reverse Direction directly.
    pairs.append(("Reversed", bool(p["reversed"])))
    pairs.append(("Occurrences", count))
    if p["layout"] == "linear":
        overall = float(p["length"]) if p["spacing_mode"] == "overall" \
            else float(p["pitch"]) * (count - 1)
        pairs += _spacing_pairs(feature, p["spacing_mode"], _LINEAR_MODE,
                                "Length", overall, float(p["pitch"]))
        pairs += _second_direction(feature, p, direction2_link)
    else:
        overall = float(p["angle"]) if p["angle_mode"] == "total" \
            else float(p["angle_pitch"]) * (count - 1)
        pairs += _spacing_pairs(feature, p["angle_mode"], _POLAR_MODE,
                                "Angle", overall, float(p["angle_pitch"]))
    return fc.apply_props(feature, pairs)


def params_from_feature(feature):
    """The Pattern dialog parameters an existing pattern feature carries (Edit Parameters)."""
    p = dict(PATTERN_DEFAULTS)
    p["layout"] = "circular" if getattr(feature, "TypeId", "").endswith("PolarPattern") \
        else "linear"
    occurrences = fc.num(getattr(feature, "Occurrences", None))
    if occurrences is not None and occurrences >= 2:
        p["count"] = int(occurrences)
    p["reversed"] = bool(getattr(feature, "Reversed", False))
    mode = getattr(feature, "Mode", None)
    if p["layout"] == "linear":
        fc.read_nums(feature, (("length", "Length"), ("pitch", "Offset")), p)
        p["spacing_mode"] = "pitch" if mode in _LINEAR_MODE["pitch"] else "overall"
        if p["spacing_mode"] == "overall" and p["count"] > 1:
            p["pitch"] = p["length"] / (p["count"] - 1)
        count2 = fc.num(getattr(feature, "Occurrences2", None))
        if count2 is not None and count2 >= 2 and getattr(feature, "Direction2", None):
            p["second"], p["count2"] = True, int(count2)
            p["reversed2"] = bool(getattr(feature, "Reversed2", False))
            fc.read_nums(feature, (("length2", "Length2"), ("pitch2", "Offset2")), p)
            if getattr(feature, "Mode2", None) in _LINEAR_MODE["pitch"]:
                p["spacing_mode2"] = "pitch"
            else:
                p["pitch2"] = p["length2"] / (p["count2"] - 1)
    else:
        fc.read_nums(feature, (("angle", "Angle"), ("angle_pitch", "Offset")), p)
        p["angle_mode"] = "pitch" if mode in _POLAR_MODE["pitch"] else "total"
        if p["angle_mode"] == "total" and p["count"] > 1:
            # A full 360 total divides by count on the host (no instance on the original).
            p["angle_pitch"] = p["angle"] / p["count"] if p["angle"] >= 360 \
                else p["angle"] / (p["count"] - 1)
    return p


def apply_mirror(feature, params, originals=None, plane_link=None, source=None,
                 normal=None, base=None):
    """Write Mirror params onto a Mirrored or Part::Mirroring-like feature.

    Feature mode: originals (Originals) and plane_link (MirrorPlane). Body mode: source
    (Source) and normal/base (Normal/Base) -- host vector objects pass through untouched, so
    the panel hands over App.Vector; plain triples from params are written as-is for stand-ins.
    Returns [(property, reason)] unhonoured.
    """
    p = mirror_merged(params)
    pairs = []
    if p["mode"] == "body":
        if source is not None:
            pairs.append(("Source", source))
        pairs.append(("Normal", normal if normal is not None else _vec3(p["normal"])))
        pairs.append(("Base", base if base is not None else _vec3(p["base"])))
    else:
        whole = p["mode"] == "united"
        if originals is not None:
            pairs.append(("Originals", [] if whole else list(originals)))
        if whole or "TransformMode" in (getattr(feature, "PropertiesList", []) or []):
            pairs.append(("TransformMode", "Whole shape" if whole else "Features"))
        if plane_link is not None:
            pairs.append(("MirrorPlane", plane_link))
    return fc.apply_props(feature, pairs)


def params_from_mirror_feature(feature):
    """The Mirror dialog parameters an existing Mirrored / Part::Mirroring carries."""
    p = dict(MIRROR_DEFAULTS)
    if getattr(feature, "TypeId", "") == "Part::Mirroring":
        p["mode"] = "body"
        normal = _vec3(getattr(feature, "Normal", None))
        base = _vec3(getattr(feature, "Base", None))
        if normal is not None:
            p["normal"] = normal
        if base is not None:
            p["base"] = base
    else:
        p["mode"] = "united" if getattr(feature, "TransformMode", "") == "Whole shape" else "feature"
    return p


def editable_pattern(obj):
    """The pattern feature Edit Parameters reopens in the Pattern dialog for obj, else None."""
    if obj is not None and getattr(obj, "TypeId", None) in FEATURE_TYPES.values():
        return obj
    return None


def editable_mirror(obj):
    """The mirror feature Edit Parameters reopens in the Mirror dialog for obj, else None."""
    if obj is not None and getattr(obj, "TypeId", None) in MIRROR_FEATURE_TYPES.values():
        return obj
    return None


def editable(obj):
    """Either family's feature, for a router that then picks the dialog by TypeId."""
    return editable_pattern(obj) or editable_mirror(obj)


class _Family:
    """The CORE surface feature_ui.FeaturePanel reads (DEFAULTS/merged/validate/NOT_OFFERED)."""

    def __init__(self, defaults, merge, check, not_offered):
        self.DEFAULTS, self.merged, self.validate = defaults, merge, check
        self.NOT_OFFERED = not_offered


PATTERN = _Family(PATTERN_DEFAULTS, merged, validate, NOT_OFFERED)
MIRROR = _Family(MIRROR_DEFAULTS, mirror_merged, validate_mirror, MIRROR_NOT_OFFERED)
# Module-level aliases so the pattern family reads like hole_core's surface.
DEFAULTS = PATTERN_DEFAULTS
