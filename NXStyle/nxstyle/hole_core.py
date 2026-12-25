# SPDX-License-Identifier: LGPL-2.1-or-later
"""What NX's Hole command decides, without FreeCAD: forms, parameters, validation, and the
mapping onto PartDesign::Hole properties.

NX's Hole (Insert > Design Feature > Hole; gap analysis §3) is a Block UI dialog: a type and
form (simple, counterbore, countersink, counterdrill, tapered), placement points with location
dimensions, diameter/depth with a drill-point tip, thread options, direction, preview. This
module holds the parameter set the NXStyle dialog edits and translates it to and from the
PartDesign::Hole feature that actually cuts the material, so the mapping is testable headless
against a stand-in feature.

Honesty rules, from the parity programme: an NX option with no PartDesign equivalent is not
offered (NOT_OFFERED, shown in the dialog), never a dead control. A property the running
FreeCAD does not have, or an enum value it does not accept, is reported by apply_to_feature
instead of being silently dropped. Exact NX field order/naming beyond the gap analysis sources
is low-confidence and follows the conventions of the existing NXStyle dialogs.
"""

import math

# Form: what the hole's profile is. Keys are ours; labels are NX's words for the forms.
FORMS = [
    ("simple", "Simple"),
    ("counterbore", "Counterbore"),
    ("countersink", "Countersink"),
    ("counterdrill", "Counterdrill"),
    ("tapered", "Tapered"),
]
FORM_LABELS = dict(FORMS)

# Depth extent: NX's Depth options that PartDesign::Hole can honour. FreeCAD's DepthType enum
# is version-dependent; apply_to_feature checks the running host's enumerations.
DEPTH_TYPES = [
    ("dimension", "Dimension"),
    ("through_all", "Through All"),
]

DRILL_POINTS = [
    ("angled", "Angled"),
    ("flat", "Flat"),
]

# NX options this dialog deliberately does not offer, with the reason shown to the user.
NOT_OFFERED = [
    ("Hole Series", "a stepped series across bodies has no PartDesign Hole equivalent"),
    ("Drill Size / Screw Clearance tables",
     "NX's standards tables differ from FreeCAD's thread tables; pick the diameter, or Threaded"),
    ("automatic location dimensions",
     "placement is the sketch's circles/arcs; dimension them in the sketch"),
    ("separate thread depth", "PartDesign threads the hole depth; there is no second depth"),
    ("start offset / extension above the face",
     "PartDesign Hole starts at the sketch plane; move the sketch to offset the hole"),
]

DEFAULTS = {
    "form": "simple",
    "cut_type": None,             # a HoleCutType value this dialog has no form for; kept as is
    "diameter": 6.0,
    "depth_type": "dimension",
    "depth": 12.0,
    "drill_point": "angled",
    "tip_angle": 118.0,
    "drill_for_depth": False,     # depth ends at the shoulder (NX) vs at the tip (FreeCAD option)
    "cut_diameter": 10.0,         # counterbore / countersink / counterdrill diameter
    "cut_depth": 5.0,             # counterbore / counterdrill depth
    "countersink_angle": 90.0,
    "tapered_angle": 2.0,         # from the axis, degrees; negative widens with depth (see _host_taper)
    "threaded": False,
    "thread_type": None,          # FreeCAD ThreadType enum value, e.g. 'ISOMetricProfile'
    "thread_size": None,          # FreeCAD ThreadSize enum value, e.g. 'M6'
    "thread_class": None,
    "thread_fit": None,
    "model_thread": False,        # cut the real thread helix (FreeCAD ModelThread)
    "reversed": False,            # direction: into the part from the sketch, or reversed
    "preview": True,
}

# form -> PartDesign HoleCutType value (None: no cut; tapered uses Tapered instead)
_CUT_TYPE = {"simple": "None", "counterbore": "Counterbore", "countersink": "Countersink",
             "counterdrill": "Counterdrill", "tapered": "None"}
_DEPTH_TYPE = {"dimension": "Dimension", "through_all": "ThroughAll"}
_DRILL_POINT = {"angled": "Angled", "flat": "Flat"}
TAPER_LIMIT = 90.0       # Taper Angle stays inside this, either way


def _host_taper(angle):
    """The dialog's Taper Angle (from the axis, as in NX) <-> PartDesign's TaperedAngle (from the face: 90 is
    cylindrical, 88 narrows by 2 degrees a side). Its own inverse."""
    return 90.0 - float(angle)


# What the host's thread enumerations hold while no thread is chosen.
NO_CHOICE = (None, "", "None", "---")


def _num(value):
    """A float from a number or a FreeCAD Quantity-like (with .Value), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    v = getattr(value, "Value", None)
    return float(v) if isinstance(v, (int, float)) else None


def merged(params=None, remembered=None):
    """DEFAULTS <- remembered <- params, known keys only."""
    out = dict(DEFAULTS)
    for source in (remembered, params):
        if source:
            out.update({k: v for k, v in source.items() if k in DEFAULTS})
    return out


def validate(params):
    """Problems with a parameter set, in dialog order; empty when it can build."""
    p = merged(params)
    problems = []
    if p["form"] == "standard":
        if not p.get("cut_type"):
            problems.append("a standard cut needs the cut type it keeps")
    elif p["form"] not in FORM_LABELS:
        problems.append(f"unknown hole form {p['form']!r}")
    if p["depth_type"] not in dict(DEPTH_TYPES):
        problems.append(f"unknown depth type {p['depth_type']!r}")
    if p["drill_point"] not in dict(DRILL_POINTS):
        problems.append(f"unknown drill point {p['drill_point']!r}")

    def positive(key, label):
        v = _num(p.get(key))
        if v is None or not math.isfinite(v) or v <= 0:
            problems.append(f"{label} must be a positive length")
            return None
        return v

    diameter = positive("diameter", "Diameter")
    depth = positive("depth", "Depth") if p["depth_type"] == "dimension" else _num(p.get("depth"))
    if p["form"] in ("counterbore", "countersink", "counterdrill"):
        cut_d = positive("cut_diameter", f"{FORM_LABELS[p['form']]} Diameter")
        if diameter is not None and cut_d is not None and cut_d <= diameter:
            problems.append(f"{FORM_LABELS[p['form']]} Diameter must be larger than Diameter")
    if p["form"] in ("counterbore", "counterdrill"):
        cut_depth = positive("cut_depth", f"{FORM_LABELS[p['form']]} Depth")
        if depth is not None and cut_depth is not None and p["depth_type"] == "dimension" \
                and cut_depth >= depth:
            problems.append(f"{FORM_LABELS[p['form']]} Depth must be less than Depth")
    if p["form"] == "countersink":
        angle = _num(p.get("countersink_angle"))
        if angle is None or not 0 < angle < 180:
            problems.append("Countersink Angle must be between 0 and 180 degrees")
    if p["form"] == "tapered":
        angle = _num(p.get("tapered_angle"))
        if angle is None or not -TAPER_LIMIT < angle < TAPER_LIMIT:
            problems.append("Taper Angle must be between -90 and 90 degrees")
    if p["drill_point"] == "angled":
        angle = _num(p.get("tip_angle"))
        if angle is None or not 0 < angle < 180:
            problems.append("Tip Angle must be between 0 and 180 degrees")
    if p["threaded"] and p.get("thread_size") in NO_CHOICE:
        problems.append("Threaded hole needs a thread size")
    return problems


def _enumerations(feature, prop):
    getter = getattr(feature, "getEnumerationsOfProperty", None)
    if getter is None:
        return None
    try:
        values = getter(prop)
    except Exception:
        return None
    return list(values) if values else None


def default_thread_type(feature):
    """The host's ISO metric thread, else its first real one; None when it offers none."""
    values = [v for v in _enumerations(feature, "ThreadType") or [] if v not in NO_CHOICE]
    if "ISOMetricProfile" in values:
        return "ISOMetricProfile"
    return values[0] if values else None


def apply_to_feature(feature, params):
    """Write params onto a PartDesign::Hole-like feature.

    Returns [(property, reason)] for everything that could not be honoured on this host
    (missing property, enum value not accepted). An empty list means the feature now says
    exactly what the dialog says. Order matters on the real feature: Threaded and ThreadType
    decide which HoleCutType/ThreadSize values exist, so they are set first.
    """
    p = merged(params)
    skipped = []
    props = set(getattr(feature, "PropertiesList", []) or [])

    def set_prop(name, value):
        if props and name not in props:
            skipped.append((name, f"this FreeCAD's Hole has no {name} property"))
            return False
        allowed = _enumerations(feature, name)
        if allowed is not None and isinstance(value, str) and value not in allowed:
            skipped.append((name, f"{value!r} is not one of {allowed} on this FreeCAD"))
            return False
        # Writing a value the host already has is not neutral: PartDesign reloads a
        # standard cut's table sizes over the sizes the feature carries.
        current = getattr(feature, name, None)
        if isinstance(value, float):
            current = _num(current)
        if current == value:
            return True
        try:
            setattr(feature, name, value)
        except Exception as e:
            skipped.append((name, str(e)))
            return False
        return True

    set_prop("Threaded", bool(p["threaded"]))
    if p["threaded"]:
        for name, key in (("ThreadType", "thread_type"), ("ThreadSize", "thread_size"),
                          ("ThreadClass", "thread_class"), ("ThreadFit", "thread_fit")):
            if p.get(key):
                set_prop(name, p[key])
        set_prop("ModelThread", bool(p["model_thread"]))
    set_prop("Tapered", p["form"] == "tapered")
    if p["form"] == "tapered":
        set_prop("TaperedAngle", _host_taper(p["tapered_angle"]))
    kept = p["cut_type"] if p["form"] in ("standard", "tapered") else None
    set_prop("HoleCutType", kept or _CUT_TYPE.get(p["form"], "None"))
    if p["form"] in ("counterbore", "countersink", "counterdrill"):
        set_prop("HoleCutDiameter", float(p["cut_diameter"]))
    if p["form"] in ("counterbore", "counterdrill"):
        set_prop("HoleCutDepth", float(p["cut_depth"]))
    if p["form"] == "countersink":
        set_prop("HoleCutCountersinkAngle", float(p["countersink_angle"]))
    # Diameter after the thread: a threaded hole's diameter follows the thread size on the
    # host, and writing the dialog's diameter last keeps the dialog the source of truth.
    set_prop("Diameter", float(p["diameter"]))
    set_prop("DepthType", _DEPTH_TYPE.get(p["depth_type"], "Dimension"))
    if p["depth_type"] == "dimension":
        set_prop("Depth", float(p["depth"]))
    set_prop("DrillPoint", _DRILL_POINT.get(p["drill_point"], "Angled"))
    if p["drill_point"] == "angled":
        set_prop("DrillPointAngle", float(p["tip_angle"]))
        set_prop("DrillForDepth", bool(p["drill_for_depth"]))
    set_prop("Reversed", bool(p["reversed"]))
    return skipped


def params_from_feature(feature):
    """The dialog parameters an existing PartDesign::Hole carries (Edit Parameters)."""
    p = dict(DEFAULTS)
    cut = getattr(feature, "HoleCutType", "None")
    form = {"Counterbore": "counterbore", "Countersink": "countersink",
            "Counterdrill": "counterdrill"}.get(cut)
    has_cut = cut not in NO_CHOICE
    if getattr(feature, "Tapered", False):
        p["form"] = "tapered"
        p["cut_type"] = cut if has_cut else None
    elif form:
        p["form"] = form
    elif has_cut:                  # a screw-standard cut set in the stock dialog
        p["form"], p["cut_type"] = "standard", cut
    else:
        p["form"] = "simple"
    for key, prop in (("diameter", "Diameter"), ("depth", "Depth"), ("tip_angle", "DrillPointAngle"),
                      ("cut_diameter", "HoleCutDiameter"), ("cut_depth", "HoleCutDepth"),
                      ("countersink_angle", "HoleCutCountersinkAngle")):
        v = _num(getattr(feature, prop, None))
        if v is not None:
            p[key] = v
    taper = _num(getattr(feature, "TaperedAngle", None))
    if p["form"] == "tapered" and taper is not None:
        p["tapered_angle"] = _host_taper(taper)
    p["depth_type"] = "through_all" if getattr(feature, "DepthType", "Dimension") == "ThroughAll" \
        else "dimension"
    p["drill_point"] = "flat" if getattr(feature, "DrillPoint", "Angled") == "Flat" else "angled"
    p["drill_for_depth"] = bool(getattr(feature, "DrillForDepth", False))
    p["threaded"] = bool(getattr(feature, "Threaded", False))
    for key, prop in (("thread_type", "ThreadType"), ("thread_size", "ThreadSize"),
                      ("thread_class", "ThreadClass"), ("thread_fit", "ThreadFit")):
        v = getattr(feature, prop, None)
        p[key] = v if isinstance(v, str) and v not in ("", "None") else None
    p["model_thread"] = bool(getattr(feature, "ModelThread", False))
    p["reversed"] = bool(getattr(feature, "Reversed", False))
    return p


def editable(obj):
    """The Hole feature Edit Parameters reopens in the NX dialog for obj, else None."""
    if obj is not None and getattr(obj, "TypeId", None) == "PartDesign::Hole":
        return obj
    return None


def not_offered_note():
    return "Not offered: " + "; ".join(f"{name} ({why})" for name, why in NOT_OFFERED)
