# SPDX-License-Identifier: LGPL-2.1-or-later
"""What NX's Edge Blend, Chamfer, Draft and Shell commands decide, without FreeCAD:
parameter sets, validation, and the mapping onto the PartDesign dressup features
(Fillet, Chamfer, Draft, Thickness) that actually change the solid.

Each command is a Block UI dialog (gap analysis §3): one dialog per command, collectors
first (edges/faces with the Curve Rule where NX has one), then the values, preview, and
OK/Apply/Cancel. This module holds the parameters those dialogs edit and translates them
to and from the host feature, so the mapping is testable headless against stand-in
features, exactly as hole_core does for Hole. ``picks`` everywhere is the dialog's
collector dict, ``{collector_key: [pick, ...]}``, a pick being anything with ``.leaf``
(the FreeCAD object the element sits on) and ``.element`` (its EdgeN/FaceN name).

Honesty rules, from the parity programme: an NX option with no PartDesign equivalent is
not offered (NOT_OFFERED per command, shown in its dialog), never a dead control. A
property the running FreeCAD does not have, or an enum value it does not accept, is
reported by apply_to_feature instead of being silently dropped. Exact NX field
order/naming beyond the gap analysis sources is low-confidence (flagged per command
below) and follows the conventions of the existing NXStyle dialogs; the host property
surface is the parametric_fc.py evidence plus the standard PartDesign properties, and
varies by FreeCAD version (UseAllEdges is a newer-host property, for one).
"""

from . import feature_core as fc

# --------------------------------------------------------------------- commands
# key -> (dialog name, PartDesign type, created object name, stock command for the icon)
COMMAND_INFO = {
    "blend": ("Edge Blend", "PartDesign::Fillet", "EdgeBlend", "PartDesign_Fillet"),
    "chamfer": ("Chamfer", "PartDesign::Chamfer", "Chamfer", "PartDesign_Chamfer"),
    "draft": ("Draft", "PartDesign::Draft", "Draft", "PartDesign_Draft"),
    "shell": ("Shell", "PartDesign::Thickness", "Shell", "PartDesign_Thickness"),
}
_TYPE_TO_COMMAND = {info[1]: key for key, info in COMMAND_INFO.items()}

# collector key -> host link property it fills (Edit Parameters reads them back)
PICK_PROPERTIES = {
    "blend": {"edges": "Base"},
    "chamfer": {"edges": "Base"},
    "draft": {"faces": "Base", "neutral": "NeutralPlane", "pull": "PullDirection"},
    "shell": {"faces": "Base"},
}
MAIN_COLLECTOR = {"blend": "edges", "chamfer": "edges", "draft": "faces", "shell": "faces"}

# NX words for the choices; keys are ours. Order/naming low-confidence beyond §3.
RADIUS_TYPES = [("constant", "Constant"), ("variable", "Variable")]
CHAMFER_TYPES = [("symmetric", "Symmetric"), ("asymmetric", "Asymmetric"),
                 ("offset_angle", "Offset and Angle")]
SHELL_DIRECTIONS = [("inside", "Inside"), ("outside", "Outside")]

# host ChamferType enum values for our chamfer types (parametric_fc.py evidence)
_CHAMFER_TYPE = {"symmetric": "Equal distance", "asymmetric": "Two distances",
                 "offset_angle": "Distance and Angle"}
_CHAMFER_TYPE_BACK = {v: k for k, v in _CHAMFER_TYPE.items()}

# Candidate start/end radius properties a host might grow for variable-radius blends.
# No known PartDesign::Fillet has any of them; apply probes and reports honestly.
_VARIABLE_RADIUS_PROPS = [("StartRadius", "EndRadius"), ("Radius1", "Radius2"),
                          ("FirstRadius", "SecondRadius")]

DEFAULTS = {
    "blend": {
        "radius_type": "constant",
        "radius": 3.0,
        "start_radius": 3.0,      # variable radius only, and only where the host allows
        "end_radius": 1.5,
        "use_all_edges": False,   # newer hosts; reported when the host has no such property
        "preview": True,
    },
    "chamfer": {
        "chamfer_type": "symmetric",
        "distance": 2.0,
        "distance2": 1.0,         # asymmetric only
        "angle": 45.0,            # offset-and-angle only, degrees
        "flip": False,            # asymmetric / offset-and-angle: swap the sides
        "use_all_edges": False,
        "preview": True,
    },
    "draft": {
        "angle": 2.0,             # degrees; sign flips the taper, Reverse Direction too
        "reversed": False,
        "preview": True,
    },
    "shell": {
        "thickness": 2.0,
        "direction": "inside",    # inside: hollow into the part; outside: material outwards
        "join": None,             # host Join enum value, only when the host enumerates it
        "mode": None,             # host Mode enum value, likewise
        "intersection": False,    # host Intersection flag, applied only when asked for
        "preview": True,
    },
}

# NX options each dialog deliberately does not offer, with the reason shown to the user.
NOT_OFFERED = {
    "blend": [
        ("Overflow behaviour",
         "PartDesign Fillet has no overflow option; the kernel decides or the blend fails"),
        ("Face Blend / Styled Blend",
         "separate NX commands with no PartDesign equivalent"),
        ("Setback / corner patch",
         "PartDesign Fillet has no setback or corner-patch control"),
        ("variable-radius law points",
         "only start/end radius, and only on a FreeCAD whose Fillet carries those "
         "properties; the status line names it when it does not"),
        ("several radius sets in one feature",
         "one radius set per feature here; Apply stays in the dialog for the next set"),
    ],
    "chamfer": [
        ("several distance sets in one feature",
         "one chamfer set per feature here; Apply stays in the dialog for the next set"),
        ("chamfer overflow / corner treatment",
         "PartDesign Chamfer has no such control; the kernel decides or it fails"),
    ],
    "draft": [
        ("Parting / Step draft",
         "PartDesign Draft tapers faces from one neutral plane; it has no parting or step type"),
        ("Variable draft",
         "PartDesign Draft has one angle for the picked faces; no per-face or law angle"),
        ("draft from edges / tangent faces",
         "only the picked faces draft here; there is no tangent-face propagation"),
    ],
    "shell": [
        ("Alternate Thickness",
         "PartDesign Thickness has one wall thickness; per-face thicknesses have no equivalent"),
        ("several thickness sets in one feature",
         "one shell per feature here; Apply stays in the dialog for another"),
    ],
}


def merged(command, params=None, remembered=None):
    """DEFAULTS[command] <- remembered <- params, known keys only."""
    return fc.merged(DEFAULTS[command], params=params, remembered=remembered)


# ------------------------------------------------------------------- validation
def validate(command, params):
    """Problems with a parameter set, in dialog order; empty when it can build."""
    p = merged(command, params)
    problems = []
    if command == "blend":
        if p["radius_type"] not in dict(RADIUS_TYPES):
            problems.append(f"unknown radius type {p['radius_type']!r}")
        elif p["radius_type"] == "variable":
            fc.positive(problems, p, "start_radius", "Start Radius")
            fc.positive(problems, p, "end_radius", "End Radius")
        else:
            fc.positive(problems, p, "radius", "Radius")
    elif command == "chamfer":
        if p["chamfer_type"] not in dict(CHAMFER_TYPES):
            problems.append(f"unknown chamfer type {p['chamfer_type']!r}")
        fc.positive(problems, p, "distance", "Distance")
        if p["chamfer_type"] == "asymmetric":
            fc.positive(problems, p, "distance2", "Distance 2")
        if p["chamfer_type"] == "offset_angle":
            fc.angle_between(problems, p, "angle", "Angle", 0, 90)
    elif command == "draft":
        angle = fc.angle_between(problems, p, "angle", "Angle", -90, 90)
        if angle == 0:
            problems.append("Angle must not be 0 degrees (that drafts nothing)")
    elif command == "shell":
        fc.positive(problems, p, "thickness", "Thickness")
        if p["direction"] not in dict(SHELL_DIRECTIONS):
            problems.append(f"unknown shell direction {p['direction']!r}")
        for key, label in (("join", "Join"), ("mode", "Mode")):
            if p[key] is not None and not isinstance(p[key], str):
                problems.append(f"{label} must be one of this FreeCAD's values")
    else:
        problems.append(f"unknown dressup command {command!r}")
    return problems


# ----------------------------------------------------------------------- apply
def _base_pair(command, feature, params, picks, skipped):
    """The Base link pair for the main collector, or None (reason in skipped)."""
    main = picks.get(MAIN_COLLECTOR[command]) or []
    link = fc.base_link(main)
    if link is not None:
        return ("Base", link)
    if main:
        skipped.append(("Base", "the picked elements sit on more than one feature; "
                                "pick them on the body's current tip"))
    elif not params.get("use_all_edges"):
        skipped.append(("Base", "nothing picked for the feature to work on"))
    # use-all-edges with no pick (Edit Parameters): the existing Base stands.
    return None


def _use_all_pair(feature, params):
    """UseAllEdges, written only when asked for or when the feature already carries it
    (so an older host is not warned about a toggle nobody touched)."""
    if params.get("use_all_edges") or getattr(feature, "UseAllEdges", False):
        return [("UseAllEdges", bool(params.get("use_all_edges")))]
    return []


def apply_to_feature(command, feature, params, picks):
    """Write params + collector picks onto a PartDesign dressup feature.

    Returns [(property, reason)] for everything that could not be honoured on this host
    (missing property, enum value not accepted, picks that form no link). An empty list
    means the feature now says exactly what the dialog says.
    """
    p = merged(command, params)
    picks = picks or {}
    skipped = []
    pairs = []
    base = _base_pair(command, feature, p, picks, skipped)
    if command == "blend":
        if p["radius_type"] == "variable":
            props = set(getattr(feature, "PropertiesList", []) or [])
            pair = next(((a, b) for a, b in _VARIABLE_RADIUS_PROPS
                         if a in props and b in props), None)
            if pair is not None:
                pairs += [(pair[0], float(p["start_radius"])),
                          (pair[1], float(p["end_radius"]))]
            else:
                skipped.append(("Variable radius",
                                "this FreeCAD's Fillet has no start/end radius properties, "
                                "so a constant Radius (the start radius) is applied instead"))
            pairs.append(("Radius", float(p["start_radius"])))
        else:
            pairs.append(("Radius", float(p["radius"])))
        pairs += _use_all_pair(feature, p)
    elif command == "chamfer":
        pairs.append(("ChamferType", _CHAMFER_TYPE.get(p["chamfer_type"], "Equal distance")))
        pairs.append(("Size", float(p["distance"])))
        if p["chamfer_type"] == "asymmetric":
            pairs.append(("Size2", float(p["distance2"])))
        if p["chamfer_type"] == "offset_angle":
            pairs.append(("Angle", float(p["angle"])))
        pairs.append(("FlipDirection",
                      bool(p["flip"]) and p["chamfer_type"] != "symmetric"))
        pairs += _use_all_pair(feature, p)
    elif command == "draft":
        neutral = fc.ref_link((picks.get("neutral") or [None])[0])
        if neutral is not None:
            pairs.append(("NeutralPlane", neutral))
        else:
            skipped.append(("NeutralPlane", "no neutral plane picked"))
        pull = fc.ref_link((picks.get("pull") or [None])[0])
        # An empty pull collector clears the link: the host then pulls along the
        # neutral plane's normal, which is what the dialog says it does.
        pairs.append(("PullDirection", pull))
        pairs.append(("Angle", float(p["angle"])))
        pairs.append(("Reversed", bool(p["reversed"])))
    elif command == "shell":
        pairs.append(("Value", float(p["thickness"])))
        pairs.append(("Reversed", p["direction"] == "inside"))  # host: Reversed = towards interior
        if p.get("join") is not None:
            pairs.append(("Join", p["join"]))
        if p.get("mode") is not None:
            pairs.append(("Mode", p["mode"]))
        if p.get("intersection") or getattr(feature, "Intersection", False):
            pairs.append(("Intersection", bool(p.get("intersection"))))
    if base is not None:
        pairs.insert(0, base)     # Base first: the elements decide what the values mean
    return skipped + fc.apply_props(feature, pairs)


# ------------------------------------------------------------------ read back
def params_from_feature(command, feature):
    """The dialog parameters an existing dressup feature carries (Edit Parameters)."""
    p = dict(DEFAULTS[command])
    if command == "blend":
        fc.read_nums(feature, (("radius", "Radius"),), p)
        p["start_radius"] = p["radius"]
        props = set(getattr(feature, "PropertiesList", []) or [])
        for start, end in _VARIABLE_RADIUS_PROPS:
            if start in props and end in props:
                p["radius_type"] = "variable"
                fc.read_nums(feature, (("start_radius", start), ("end_radius", end)), p)
                break
        p["use_all_edges"] = bool(getattr(feature, "UseAllEdges", False))
    elif command == "chamfer":
        p["chamfer_type"] = _CHAMFER_TYPE_BACK.get(getattr(feature, "ChamferType", None),
                                                   "symmetric")
        fc.read_nums(feature, (("distance", "Size"), ("distance2", "Size2"),
                               ("angle", "Angle")), p)
        p["flip"] = bool(getattr(feature, "FlipDirection", False))
        p["use_all_edges"] = bool(getattr(feature, "UseAllEdges", False))
    elif command == "draft":
        fc.read_nums(feature, (("angle", "Angle"),), p)
        p["reversed"] = bool(getattr(feature, "Reversed", False))
    elif command == "shell":
        fc.read_nums(feature, (("thickness", "Value"),), p)
        p["direction"] = "inside" if getattr(feature, "Reversed", False) else "outside"
        for key, prop in (("join", "Join"), ("mode", "Mode")):
            v = getattr(feature, prop, None)
            p[key] = v if isinstance(v, str) and v else None
        p["intersection"] = bool(getattr(feature, "Intersection", False))
    return p


def editable(obj):
    """(command_key, obj) when Edit Parameters reopens obj in an NX dressup dialog."""
    command = _TYPE_TO_COMMAND.get(getattr(obj, "TypeId", None)) if obj is not None else None
    return (command, obj) if command is not None else None


def not_offered_note(command):
    return fc.not_offered_note(NOT_OFFERED[command])


class CommandCore:
    """One command's facade in the shape feature_ui.FeaturePanel expects of CORE
    (DEFAULTS, NOT_OFFERED, merged, validate), as hole_core is for Hole."""

    def __init__(self, command):
        self.command = command
        self.DEFAULTS = DEFAULTS[command]
        self.NOT_OFFERED = NOT_OFFERED[command]

    def merged(self, params=None, remembered=None):
        return merged(self.command, params=params, remembered=remembered)

    def validate(self, params):
        return validate(self.command, params)


CORES = {command: CommandCore(command) for command in COMMAND_INFO}
