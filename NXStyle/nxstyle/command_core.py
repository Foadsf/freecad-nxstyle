# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the command controller decides, without FreeCAD: typed lengths, the Boolean options of Extrude and
Revolve, Extrude's limits, draft and body type, Revolve's axis and limits, and sections of picked curves.

NX's Extrude has one Boolean list: None (a new body), Unite, Subtract, Intersect, and a target body to combine
with. PartDesign has no Boolean property: a Pad adds to its Body, a Pocket removes from it, a separate solid is
a separate Body, and Intersect is an additive tool feature in its own Body combined into the target by a
PartDesign Boolean (Common), as the primitives do. The controller maps the NX choice onto those features
(Revolution and Groove for Revolve, a Part::Extrusion with Solid off for a Sheet) and states every choice it
cannot map instead of approximating it.

A section is the curves NX's Section collector holds. FreeCAD's Profile names them as sub-elements of one sketch
('Edge3'); outside sketch edit those names follow the sketch shape's edge order, not the geometry index.
"""

import re

# ------------------------------------------------------------------ lengths
LENGTH_UNITS = {
    "mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0, "um": 1e-3, "µm": 1e-3, "μm": 1e-3, "nm": 1e-6,
    "in": 25.4, "inch": 25.4, '"': 25.4, "ft": 304.8, "'": 304.8, "thou": 0.0254, "mil": 0.0254,
}
_NUMBER = re.compile(r"^\s*([+-]?)\s*([0-9]*[.,]?[0-9]*)\s*([A-Za-zµμ\"']*)\s*$")


class UnitError(ValueError):
    pass


def parse_length(text, decimal=".", default_unit="mm"):
    """Typed length text -> millimetres. decimal is the field's decimal separator ('.' or ','); the other
    one is refused, not guessed: in a ',' locale Qt reads '3.175' as 3175."""
    t = (text or "").replace("−", "-").strip()
    if not t:
        raise UnitError("no value")
    if t.startswith("=") or any(op in t for op in "*/()"):
        raise UnitError(f"'{text}' is an expression; only plain lengths are read here")
    other = "," if decimal == "." else "."
    m = _NUMBER.match(t)
    if not m or not m.group(2) or m.group(2) in ".,":
        raise UnitError(f"'{text}' is not a length")
    sign, num, unit = m.groups()
    if other in num:
        raise UnitError(f"'{text}': the decimal separator here is '{decimal}'")
    unit = unit or default_unit
    key = unit if unit in LENGTH_UNITS else unit.lower()
    if key not in LENGTH_UNITS:
        raise UnitError(f"'{unit}' is not a length unit")
    value = float(num.replace(decimal, ".")) * LENGTH_UNITS[key]
    return -value if sign == "-" else value


def read_back_issue(text, read_mm, decimal=".", tol=1e-6):
    """The message for a field that took typed text as another length than the text says, else None.

    The case it exists for: '3.175' typed where ',' is the decimal separator, which the field reads as
    3175 mm. Text this module cannot read (an expression, an angle) gives None: nothing to compare."""
    try:
        meant = parse_length(text, decimal)
    except UnitError:
        other = "," if decimal == "." else "."
        try:
            meant = parse_length(text, other)
        except UnitError:
            return None
        if abs(meant - read_mm) <= tol * max(1.0, abs(meant)):
            return None
        return (f"'{text}' was read as {read_mm:g} mm: the decimal separator here is '{decimal}' "
                f"(type {text.replace(other, decimal)} for {meant:g} mm)")
    if abs(meant - read_mm) <= tol * max(1.0, abs(meant)):
        return None
    return f"'{text}' means {meant:g} mm, but the field read {read_mm:g} mm"


# ------------------------------------------------------------------ Extrude
BOOLEANS = [("new_body", "None"), ("unite", "Unite"), ("subtract", "Subtract"), ("intersect", "Intersect")]
LABELS = dict(BOOLEANS)
BODY_TYPES = [("solid", "Solid"), ("sheet", "Sheet")]

# No Boolean is refused outright any more; what cannot be built (a target without a solid, a Sheet combined
# with a Boolean, a start limit off the sketch plane) is refused by the plan/limits functions with its reason.
UNSUPPORTED = {}
SECTION_ONE_SKETCH = "FreeCAD's Profile is one object: the section takes the curves of one sketch"
SECTION_OFFSET = ("Section Offset (in-plane) is not offered: FreeCAD's Offset is the up-to-face offset, not "
                  "NX's offset of the section")
SHEET_CURVES = ("a Sheet from picked curves is not offered: Part's Extrude takes a whole sketch; use Inferred "
                "Curves, or Body type Solid")
START_OFFSET = ("a start limit off the sketch plane is not offered: FreeCAD extrudes from the sketch plane, "
                "so one limit must be 0 or the two must lie on opposite sides of it")

# NX Extrude options and what this Extrude does with each (shown in the command panel and in the docs)
EXTRUDE_OPTIONS = [
    ("Boolean None (a new body)", "supported", "a Pad that starts a Body: in the sketch's Body while it has no "
                                             "solid, otherwise in a new Body through a sub-shape binder"),
    ("Boolean Unite", "supported", "a Pad in the target Body (through a sub-shape binder when the sketch is "
                                   "in another Body)"),
    ("Boolean Subtract", "supported", "a Pocket in the target Body (through a sub-shape binder when the "
                                      "sketch is in another Body)"),
    ("Boolean Intersect", "supported", "a Pad in a new tool Body, combined into the target Body by a "
                                       "PartDesign Boolean (Common); an Intersect that leaves nothing is an error"),
    ("Boolean target body", "supported", "the Body list holds the bodies with a solid and the sketch's Body; "
                                         "the sketch's Body, else the only solid body, is taken by itself"),
    ("Section of picked curves (Single, Tangent, Connected Curves)", "supported",
     "the picked curves of one sketch become the Profile; Inferred Curves takes the whole sketch"),
    ("Section from several sketches, or from edges of a solid", "not supported", SECTION_ONE_SKETCH),
    ("Limits Value, Symmetric Value, Until Next, Until Selected, Through All", "supported",
     "the FreeCAD panel's Type list (Dimension, Symmetric, To first, Up to face, Through all); the box's "
     "Start and End fields set Dimension, Symmetric and Two sided"),
    ("Limits Start 0, End d, Reverse Direction", "supported", "Dimension d with Reversed ticked (NX: -ZC 0.5 in)"),
    ("Limits Start -a, End b", "supported", "Two dimensions: Length b, 2nd length a; a = b is Symmetric"),
    ("Start limit other than 0 on one side", "not supported", START_OFFSET),
    ("Until Extended", "not supported", "no FreeCAD equivalent"),
    ("Draft from start limit", "supported", "the box's Draft angle is the Pad's or Pocket's Taper angle "
                                            "(and its 2nd taper angle for a two-sided extrude, where the "
                                            "feature has one)"),
    ("Draft from section, asymmetric or matched ends", "not supported",
     "FreeCAD has one taper angle per side, from the sketch plane; there is no draft-from-section, "
     "asymmetric or matched-ends variant"),
    ("Offset (single, two-sided, symmetric)", "not supported", SECTION_OFFSET),
    ("Body type Sheet", "supported", "Boolean None only: a Part::Extrusion with Solid off, from a whole sketch; "
                                     "a Sheet from picked curves, or with Unite, Subtract or Intersect, is refused"),
    ("Change the Boolean when editing", "supported",
     "Unite and Subtract swap the Pad for a Pocket (or the Revolution for a Groove) in place; None, "
     "Intersect and a new target body on edit are not offered"),
]

DIRECTION_NOTE = ("Subtract cuts into the part (against the sketch normal) and Unite, Intersect or None build "
                  "along it, unless Reversed is ticked; NX keeps one direction for every Boolean. The box's "
                  "Start and End are measured along the direction the feature extrudes.")
SHORT_NOTE = ("Subtract cuts into the part unless Reversed. Not offered: start limit off the sketch plane, "
              "Until Extended, draft from section, section Offset, multi-sketch sections.")


def unsupported_summary():
    return "; ".join(name for name, status, _ in EXTRUDE_OPTIONS if status == "not supported")


def options_tooltip(options=None, note=DIRECTION_NOTE):
    """Every NX option with what this command does with it (the command box's tooltip); Extrude's by default."""
    rows = [f"{name}: {status} ({how})" for name, status, how in (options or EXTRUDE_OPTIONS)]
    return "\n".join(([note, ""] if note else []) + rows)


def infer_boolean(requested, has_body, has_solid):
    """NX's inferred Boolean: Unite onto the part, None (a new body) when there is nothing to unite with."""
    if requested:
        return requested
    return "unite" if has_body and has_solid else "new_body"


def infer_target(candidates, sketch_body=None):
    """The target body NX takes by itself: the sketch's Body when it has a solid, else the only body with a
    solid, else None (the user picks). candidates: (name, has_solid) pairs."""
    solids = [name for name, has_solid in candidates if has_solid]
    if sketch_body is not None and sketch_body in solids:
        return sketch_body
    return solids[0] if len(solids) == 1 else None


def plan_feature(mode, has_body, has_solid, body_label="the Body", add="PartDesign::Pad", cut="PartDesign::Pocket",
                 target=None, target_solid=None, target_label=None, body_type="solid"):
    """How a Boolean choice is built: {'feature': type id, 'body': where the feature is made ('sketch', 'new',
    'target', or 'none' for a Sheet), 'common': a PartDesign Boolean (Common) wraps it into the target,
    'binder': the profile reaches the feature through a sub-shape binder, 'target': 'sketch', a body name or
    None, 'body_type': 'solid' or 'sheet'}, with add the feature that adds material (Pad, Revolution) and cut
    the one that removes it (Pocket, Groove). target is None (infer: the sketch's Body, or a new body for
    None), 'sketch', 'new', or the name of another Body, whose solidity target_solid states. Raises
    CommandError with the reason when it cannot be built."""
    if mode not in LABELS:
        raise CommandError(f"unknown Boolean '{mode}'")
    if body_type not in dict(BODY_TYPES):
        raise CommandError(f"unknown body type '{body_type}'")
    if body_type == "sheet":
        if add != "PartDesign::Pad":
            raise CommandError("Body type Sheet is an Extrude option: a Revolution makes a solid")
        if mode != "new_body":
            raise CommandError(f"a Sheet body with Boolean {LABELS[mode]} is not offered: a sheet is not "
                               "combined with a target body here; choose None, or Body type Solid")
        if target not in (None, "new"):
            raise CommandError("a Sheet body has no target body: choose None for its Boolean")
        return {"feature": "Part::Extrusion", "body": "none", "common": False, "binder": False,
                "target": None, "body_type": "sheet", "solid": False}
    if mode == "new_body":
        if target in (None, "new"):
            body = "sketch" if has_body and not has_solid else "new"
            return {"feature": add, "body": body, "common": False, "binder": body == "new",
                    "target": None, "body_type": "solid"}
        if target == "sketch":
            if has_body and not has_solid:
                return {"feature": add, "body": "sketch", "common": False, "binder": False,
                        "target": None, "body_type": "solid"}
            raise CommandError(f"None starts a new body, and {body_label} already has a solid: choose Unite, "
                               "Subtract or Intersect to combine with it")
        raise CommandError(f"None makes a new body, so {target_label or target} cannot be its target: choose "
                           "Unite, Subtract or Intersect to combine with it")
    feature = add if mode in ("unite", "intersect") else cut
    if target in (None, "sketch"):
        if not has_body:
            raise CommandError(f"{LABELS[mode]} needs a target body: the sketch is not in a Body; pick a "
                               "target body with a solid in Body")
        if not has_solid:
            raise CommandError(f"{LABELS[mode]} needs a solid in {body_label}, which has none yet: choose "
                               "None for a new body, or pick another target body")
        body = "new" if mode == "intersect" else "sketch"     # Intersect's tool lives in its own Body
        return {"feature": feature, "body": body, "common": mode == "intersect",
                "binder": mode == "intersect", "target": "sketch", "body_type": "solid"}
    if target == "new":
        raise CommandError(f"{LABELS[mode]} needs an existing target body with a solid: pick one in Body")
    if not target_solid:
        raise CommandError(f"{LABELS[mode]} needs a solid in {target_label or target}, which has none yet: "
                           "choose None for a new body, or pick another target body")
    body = "new" if mode == "intersect" else "target"
    return {"feature": feature, "body": body, "common": mode == "intersect", "binder": True,
            "target": target, "body_type": "solid"}


def plan_extrude(mode, has_body, has_solid, body_label="the Body", target=None, target_solid=None,
                 target_label=None, body_type="solid"):
    return plan_feature(mode, has_body, has_solid, body_label, target=target, target_solid=target_solid,
                        target_label=target_label, body_type=body_type)


def plan_revolve(mode, has_body, has_solid, body_label="the Body", target=None, target_solid=None,
                 target_label=None, body_type="solid"):
    return plan_feature(mode, has_body, has_solid, body_label, "PartDesign::Revolution", "PartDesign::Groove",
                        target=target, target_solid=target_solid, target_label=target_label,
                        body_type=body_type)


def mode_of(type_id, has_base, common=False):
    """The NX Boolean an existing Pad, Pocket, Revolution or Groove stands for. common: its Body is the tool
    of a PartDesign Boolean (Common), so it is an Intersect; a sheet Part::Extrusion is a None."""
    if common:
        return "intersect"
    if type_id in ("PartDesign::Pocket", "PartDesign::Groove"):
        return "subtract"
    if type_id == "Part::Extrusion":
        return "new_body"
    return "unite" if has_base else "new_body"


def result_check(mode, base_volume, volume, base_solids=0, solids=0, noun="extrusion", rel=1e-9):
    """('error' | 'warning', text) for a result that is not what the Boolean promises, else None: a Unite that
    would leave a separate solid or adds nothing, a Subtract that removes nothing, an Intersect that leaves
    nothing (an error: NX reports the tool missing the target)."""
    eps = rel * max(base_volume, volume, 1.0)
    if mode == "unite":
        if solids > base_solids and base_solids:
            return "error", (f"Unite would leave a separate solid: the {noun} does not touch the part "
                             "(choose None for a new body)")
        if volume <= base_volume + eps:
            return "warning", f"Unite adds nothing: the {noun} lies inside the part"
    elif mode == "subtract" and volume >= base_volume - eps:
        return "warning", f"Subtract removes nothing: the {noun} does not reach the part (Reversed?)"
    elif mode == "intersect" and (solids == 0 or volume <= eps):
        return "error", f"Intersect leaves nothing: the {noun} does not meet the target body"
    return None


def result_warning(mode, base_volume, volume, rel=1e-9, noun="extrusion"):
    """The warning half of result_check (kept for callers that only warn)."""
    check = result_check(mode, base_volume, volume, noun=noun, rel=rel)
    return check[1] if check and check[0] == "warning" else None


# ------------------------------------------------------------------ Extrude limits and draft
DRAFT_MAX = 89.0                     # degrees; a taper at or past 90° folds the walls back on themselves


def validate_draft(angle, angle2=None):
    """The Draft angle(s) as floats, or CommandError: a taper angle must stay inside ±90°."""
    out = []
    for label, value in (("Draft angle", angle), ("2nd draft angle", angle2)):
        if value is None:
            out.append(None)
            continue
        value = float(value)
        if not (-DRAFT_MAX <= value <= DRAFT_MAX):
            raise CommandError(f"{label} {value:g}° is outside ±{DRAFT_MAX:g}°: the walls would fold back")
        out.append(value)
    return out[0], out[1]


def extrude_limits(start, end, tol=1e-9):
    """NX Start and End (mm, along the direction the feature extrudes) -> the Pad's or Pocket's
    {'Type', 'Length', 'Length2', 'Midplane', 'SideType', 'Reversed'}. FreeCAD extrudes from the sketch
    plane: Dimension one way, Two sided a length each way, Symmetric half each way. A pair on one side of
    the plane, neither of them 0, is a start offset and is refused by name."""
    lo, hi = min(float(start), float(end)), max(float(start), float(end))
    if hi - lo <= tol:
        raise CommandError("the Start and End limits are equal: nothing to extrude")
    if abs(lo) <= tol:
        return {"Type": "Length", "Length": hi, "Length2": 0.0, "Midplane": False,
                "SideType": "One side", "Reversed": False}
    if abs(hi) <= tol:
        return {"Type": "Length", "Length": -lo, "Length2": 0.0, "Midplane": False,
                "SideType": "One side", "Reversed": True}
    if lo < 0 < hi:
        if abs(hi + lo) <= tol * max(1.0, hi):
            return {"Type": "Length", "Length": hi - lo, "Length2": 0.0, "Midplane": True,
                    "SideType": "Symmetric", "Reversed": False}
        return {"Type": "TwoLengths", "Length": hi, "Length2": -lo, "Midplane": False,
                "SideType": "Two sides", "Reversed": False}
    raise CommandError(f"Start {start:g} mm and End {end:g} mm are on the same side of the sketch plane: "
                       + START_OFFSET)


def extrude_limits_of(type_, length, length2=0.0, midplane=False, reversed_=False, side=None):
    """The (Start, End) an existing Pad or Pocket shows, or None for a type set in FreeCAD's panel
    (Through all, Up to face). side is the feature's SideType where it has one."""
    if type_ not in ("Length", "TwoLengths"):
        return None
    if side == "Symmetric" or (side is None and midplane):
        return (-length / 2.0, length / 2.0)
    if side == "Two sides" or type_ == "TwoLengths":
        return (-length, length2) if reversed_ else (-length2, length)
    return (-length, 0.0) if reversed_ else (0.0, length)


# ------------------------------------------------------------------ Sheet (Part::Extrusion)
def extrusion_limit_props(lim):
    """Part::Extrusion's names for an extrude_limits result (it has no Type, Length or Midplane). Symmetric
    splits LengthFwd over both sides; Reversed turns both sides round."""
    two = lim["SideType"] == "Two sides"
    return {"LengthFwd": lim["Length"], "LengthRev": lim["Length2"] if two else 0.0,
            "Symmetric": lim["SideType"] == "Symmetric", "Reversed": lim["Reversed"]}


def extrusion_draft_props(draft, symmetric):
    """TaperAngle tapers the forward side and TaperAngleRev the reverse one, a symmetric extrusion's too,
    which takes the one draft angle on both."""
    first, second = draft[0], draft[1] or 0.0
    return {"TaperAngle": first, "TaperAngleRev": first if symmetric else second}


def extrusion_limits_of(forward, reverse, symmetric, reversed_):
    """The (Start, End) a Part::Extrusion shows, or None when its length is Dir's own (both lengths 0)."""
    if symmetric and forward:
        return (-forward / 2.0, forward / 2.0)
    if not forward and not reverse:
        return None
    return (0.0 - forward, reverse) if reversed_ else (0.0 - reverse, forward)


# ------------------------------------------------------------------ Boolean on edit
# old feature type -> {NX Boolean: replacement type}; only the add/cut swap in the same Body is offered
SWAPS = {
    "PartDesign::Pad": {"subtract": "PartDesign::Pocket"},
    "PartDesign::Pocket": {"unite": "PartDesign::Pad"},
    "PartDesign::Revolution": {"subtract": "PartDesign::Groove"},
    "PartDesign::Groove": {"unite": "PartDesign::Revolution"},
}
SWAP_COPY = {
    "PartDesign::Pad": ("Profile", "BaseFeature", "Type", "SideType", "Length", "Length2", "Midplane",
                        "Reversed", "UpToFace", "Offset", "TaperAngle", "TaperAngle2", "UseCustomVector",
                        "Direction", "ReferenceAxis"),
    "PartDesign::Revolution": ("Profile", "BaseFeature", "Type", "SideType", "Angle", "Angle2", "Midplane",
                               "Reversed", "UpToFace", "Offset", "ReferenceAxis"),
}
SWAP_COPY["PartDesign::Pocket"] = SWAP_COPY["PartDesign::Pad"]
SWAP_COPY["PartDesign::Groove"] = SWAP_COPY["PartDesign::Revolution"]


def swap_plan(old_type, new_mode, referencing=(), target_change=False, common=False, has_base=True):
    """Changing the Boolean of an existing feature: {'feature': replacement type, 'copy': properties carried
    over, 'rewire': what must point at the replacement}. Only Unite <-> Subtract in the same Body: None and
    Intersect would move the feature to another Body (or wrap it), and a new target body likewise; those, an
    Intersect's tool, and a feature later features refer to (dressup Base links and the like, named in
    referencing) are refused with the reason instead of breaking silently."""
    if common:
        raise CommandError("changing the Boolean of an Intersect is not offered: its tool feature is wrapped "
                           "by a PartDesign Boolean (Common); delete it and extrude again")
    if target_change:
        raise CommandError("changing the target body of an existing feature is not offered: the feature "
                           "would move to another Body; delete it and extrude again")
    if new_mode not in LABELS:
        raise CommandError(f"unknown Boolean '{new_mode}'")
    if new_mode in ("new_body", "intersect"):
        raise CommandError(f"changing an existing feature to {LABELS[new_mode]} is not offered: it would "
                           "move the feature to another Body or wrap it in a Boolean; delete it and "
                           "extrude again")
    if old_type not in SWAPS:
        raise CommandError(f"changing the Boolean of a {old_type.split('::')[-1]} is not offered")
    if not has_base:
        raise CommandError("changing the Boolean of the first solid in its Body is not offered: Unite and "
                           "Subtract need a solid before it; delete it and extrude again")
    if mode_of(old_type, True) == new_mode:
        raise CommandError(f"it is already {LABELS[new_mode]}")
    if referencing:
        raise CommandError(f"{', '.join(referencing)} refer{'s' if len(referencing) == 1 else ''} to this "
                           "feature: changing its Boolean would break that reference; delete the referring "
                           "feature first, or delete this one and extrude again")
    return {"feature": SWAPS[old_type][new_mode], "copy": SWAP_COPY[old_type],
            "rewire": ("BaseFeature of the next feature", "Body Tip", "Body group order")}


# ------------------------------------------------------------------ Revolve
REVOLVE_OPTIONS = [
    ("Boolean None, Unite, Subtract, Intersect with a target body", "supported",
     "a Revolution (None, Unite), a Groove (Subtract), or a Revolution in a tool Body combined into the "
     "target by a PartDesign Boolean (Common) for Intersect, as Extrude"),
    ("Section of picked curves (Single, Tangent, Connected Curves)", "supported",
     "the picked curves of one sketch become the Profile; Inferred Curves takes the whole sketch"),
    ("Section from several sketches, or from edges of a solid", "not supported", SECTION_ONE_SKETCH),
    ("Axis Specify Vector XC, YC, ZC and reversed, Specify Point", "supported",
     "through the origin: the Body's own axis (reversed: Reversed); elsewhere: a datum line the Revolve keeps"),
    ("Axis a sketch axis or a sketch line", "supported", "the sketch's H or V axis, or the picked line"),
    ("Limits Start and End angle", "supported",
     "from the sketch plane: Angle; on both sides of it: Two angles (FreeCAD's 2nd angle is minus the Start)"),
    ("Start and End angle on the same side of the sketch plane, neither 0", "not supported",
     "FreeCAD revolves from the sketch plane"),
    ("Limits Until Selected", "supported", "the FreeCAD panel's Type list (Up to face)"),
    ("Offset, Draft, Body type Sheet", "not supported", "no FreeCAD equivalent in a Revolution"),
    ("Change the Boolean when editing", "supported",
     "Unite and Subtract swap the Revolution for a Groove in place; None, Intersect and a new target body "
     "on edit are not offered"),
]
REVOLVE_NOTE = ("Not offered: Start and End on one side of the sketch plane, Offset, Draft, Sheet. "
                "An axis off the origin is kept as a datum line.")

# Specify Vector: (key, label, the Body axis, reversed)
VECTORS = [("XC", "XC", "X", False), ("YC", "YC", "Y", False), ("ZC", "ZC", "Z", False),
           ("-XC", "−XC", "X", True), ("-YC", "−YC", "Y", True), ("-ZC", "−ZC", "Z", True)]
AXIS_DIRS = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
SKETCH_AXES = [("sketch_h", "Sketch H axis", "H_Axis"), ("sketch_v", "Sketch V axis", "V_Axis")]


def revolve_axis(vector, point=(0.0, 0.0, 0.0), tol=1e-9):
    """The reference an NX axis (Specify Vector, Specify Point) is built on:
    {'kind': 'origin', 'axis': 'X', 'reversed': bool} through the origin, {'kind': 'sketch', 'sub': 'H_Axis'}
    for a sketch axis, {'kind': 'sketch', 'sub': 'Edge3'} for a sketch line ('line:Edge3'), or
    {'kind': 'datum', 'point': p, 'direction': d, 'reversed': False} for a vector through another point."""
    if vector.startswith("line:"):
        return {"kind": "sketch", "sub": vector[5:], "reversed": False}
    for key, _label, sub in SKETCH_AXES:
        if vector == key:
            return {"kind": "sketch", "sub": sub, "reversed": False}
    for key, _label, axis, rev in VECTORS:
        if vector == key:
            if all(abs(c) <= tol for c in point):
                return {"kind": "origin", "axis": axis, "reversed": rev}
            d = tuple(-c if rev else c for c in AXIS_DIRS[axis])
            return {"kind": "datum", "point": tuple(point), "direction": d, "reversed": False}
    raise CommandError(f"unknown vector '{vector}'")


def vector_of(kind, sub, reversed_):
    """The Specify Vector entry an existing ReferenceAxis stands for: kind 'origin' (sub 'X_Axis'), 'sketch'
    (sub 'H_Axis', 'Edge3') or 'other'; None when there is no entry for it (a datum line, an edge of a solid)."""
    if kind == "origin":
        axis = sub[:1].upper()
        return next((k for k, _l, a, r in VECTORS if a == axis and r == bool(reversed_)), None)
    if kind == "sketch":
        hit = next((k for k, _l, s in SKETCH_AXES if s == sub), None)
        return hit or (f"line:{sub}" if sub.startswith("Edge") else None)
    return None


def revolve_limits(start, end, tol=1e-9):
    """NX Start and End angle (degrees) -> the Revolution's {'Type', 'Angle', 'Angle2', 'flip'}. FreeCAD revolves
    from the sketch plane: Angle one way, the 2nd angle the other; flip says the sweep runs the other way round
    the axis (the Revolution's Reversed, combined with a reversed vector). Raises CommandError otherwise."""
    lo, hi = min(start, end), max(start, end)
    if hi - lo <= tol:
        raise CommandError("the Start and End angles are equal: nothing to revolve")
    if hi - lo > 360 + tol:
        raise CommandError(f"End minus Start is {hi - lo:g}°: at most 360°")
    if abs(lo) <= tol:
        return {"Type": "Angle", "Angle": hi, "Angle2": 0.0, "flip": False}
    if abs(hi) <= tol:
        return {"Type": "Angle", "Angle": -lo, "Angle2": 0.0, "flip": True}
    if lo < 0 < hi:
        return {"Type": "TwoAngles", "Angle": hi, "Angle2": -lo, "flip": False}
    raise CommandError(f"Start {start:g}° and End {end:g}° are on the same side of the sketch plane: FreeCAD "
                       "revolves from the sketch plane, so one of them must be 0 or on the other side")


def limits_of(type_, angle, angle2, flip=False, midplane=False):
    """The (Start, End) an existing Revolution shows, or None for a type set in FreeCAD's panel (Up to face)."""
    if midplane and type_ == "Angle":
        return (-angle / 2.0, angle / 2.0)
    if type_ == "Angle":
        return (0.0, -angle) if flip else (0.0, angle)
    if type_ == "TwoAngles":
        return (-angle, angle2) if flip else (-angle2, angle)
    return None


# ------------------------------------------------------------------ sections
def section_from_picks(picks):
    """Picks of a section -> (sketch, edges): edges None for the whole sketch. picks: (sketch, element) with
    element '' for a whole sketch or 'EdgeN' for one of its curves; the first sketch is the section's, picks of
    other sketches come back as refused. Returns (sketch, edges, refused)."""
    sketch, edges, whole, refused = None, [], False, []
    for sk, element in picks:
        if sketch is None:
            sketch = sk
        if sk != sketch:
            refused.append((sk, element))
            continue
        if not element:
            whole = True
        elif element.startswith("Edge") and element not in edges:
            edges.append(element)
        elif not element.startswith("Edge"):
            refused.append((sk, element))
    if sketch is None:
        return None, None, refused
    return sketch, (None if whole or not edges else sort_edges(edges)), refused


def sort_edges(edges):
    """'Edge10' after 'Edge9'."""
    def n(e):
        try:
            return int(e[4:])
        except ValueError:
            return 0
    return sorted(set(edges), key=n)


def add_to_section(section, picked):
    """The section after picking curves (its whole sketch: None; no section yet: []). Picking curves of a whole
    sketch section starts a section of just those curves."""
    if section is None:
        return sort_edges(picked)
    return sort_edges(list(section) + list(picked))


def remove_from_section(section, removed):
    if section is None:
        return None
    return [e for e in section if e not in set(removed)]


def section_gaps(records, edges):
    """Where the curves of a section do not form closed loops: (open ends, branch points), as vertex keys. records:
    {edge: (v0, v1, ...)} as for selection_core.chain. A loop needs exactly two curves at each of its points; a
    closed curve (a circle) has v0 == v1 and closes itself."""
    degree = {}
    for e in edges:
        if e not in records:
            continue
        v0, v1 = records[e][0], records[e][1]
        if v0 == v1:
            continue
        degree[v0] = degree.get(v0, 0) + 1
        degree[v1] = degree.get(v1, 0) + 1
    return sorted(v for v, n in degree.items() if n == 1), sorted(v for v, n in degree.items() if n > 2)


def section_problem(records, edges):
    """The reason a section of curves cannot be a profile, or ''."""
    if edges is not None and not edges:
        return "the section is empty: select curves"
    if edges is None:
        return ""
    missing = [e for e in edges if e not in records]
    if missing:
        return f"{', '.join(missing)} not found in the sketch"
    ends, branches = section_gaps(records, edges)
    if ends:
        return f"the section is open at {len(ends)} point{'s' if len(ends) != 1 else ''}: select the curves that close it"
    if branches:
        return (f"the section branches at {len(branches)} point{'s' if len(branches) != 1 else ''} (three or more "
                "curves meet): Single Curve picks one of them")
    return ""


def match_edges(geometry, edges, tol=1e-6):
    """Which shape edge (outside sketch edit, 'EdgeN' follows the sketch shape's order, not the geometry's) each
    geometry is. geometry: {index: (start, end, mid)}; edges: {'EdgeN': (start, end, mid)}; an edge may run either
    way. Returns {index: 'EdgeN'}; a geometry without a matching edge (construction, a point) is left out."""
    def near(a, b):
        return all(abs(x - y) <= tol for x, y in zip(a, b))

    out, used = {}, set()
    for i, (s, e, m) in geometry.items():
        for name, (s2, e2, m2) in edges.items():
            if name in used or not near(m, m2):
                continue
            if (near(s, s2) and near(e, e2)) or (near(s, e2) and near(e, s2)):
                out[i] = name
                used.add(name)
                break
    return out


def undo_steps_added(before, after):
    """How many undo steps were added, from the undo names (newest first) before and after. FreeCAD's undo list
    has a size limit: a full one drops its oldest step for each new one, so its count stays the same. The
    smallest number of new steps that explains the two lists; None when none does (an undo, a cleared list)."""
    before, after = list(before), list(after)
    if len(after) < len(before):
        return None
    # at least one old step must still be there to line the lists up, unless there was none
    for k in range(len(after) - len(before), len(after) + (0 if before else 1)):
        if after[k:] == before[:len(after) - k]:
            return k
    return None


class CommandError(ValueError):
    pass
