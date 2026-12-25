# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Sketcher parity decisions, without FreeCAD or Qt (tranche 5).

The pure half of: dynamic dimensions and scale-to-first-dimension, the Relations
Browser model, the NX dimension dialog's validation, inference settings, Project
Curve's reference-by-default semantics, and Pattern Curve layouts (rectangular,
circular, general point-set). sketch_parity_host.py runs these over a real
sketch; sketch_parity_ui.py presents them. Original layout and wording only.

Named limits (also shown in the dialogs, never dead controls): see NOT_OFFERED.
"""

import math
import re

# ------------------------------------------------------------------ dynamic dimensions
# tool -> [(field key, label, unit)] shown live beside the pointer while drawing.
# Profile's fields are sketch_profile's (stage-dependent); the others are the
# host tools' on-view fields, labelled and Tab-cycled by sketch_parity_ui.
DYNAMIC_FIELDS = {
    "profile_first": (("x", "XC", "mm"), ("y", "YC", "mm")),
    "profile_line": (("length", "Length", "mm"), ("angle", "Angle", "deg")),
    "profile_arc": (("radius", "Radius", "mm"), ("sweep", "Sweep", "deg")),
    "line_first": (("x", "XC", "mm"), ("y", "YC", "mm")),
    "line": (("length", "Length", "mm"), ("angle", "Angle", "deg")),
    "rectangle_first": (("x", "XC", "mm"), ("y", "YC", "mm")),
    "rectangle": (("width", "Width", "mm"), ("height", "Height", "mm")),
    "circle_centre": (("x", "XC", "mm"), ("y", "YC", "mm")),
    "circle": (("radius", "Radius", "mm"),),
}
DYNAMIC_TOOLS = {          # host command -> (first-point fields, dimension fields)
    "Sketcher_CreatePolyline": ("profile_first", "profile_line"),
    "Sketcher_CreateLine": ("line_first", "line"),
    "Sketcher_CompLine": ("line_first", "line"),
    "Sketcher_CreateRectangle": ("rectangle_first", "rectangle"),
    "Sketcher_CompCreateRectangles": ("rectangle_first", "rectangle"),
    "Sketcher_CreateCircle": ("circle_centre", "circle"),
    "Sketcher_CompCreateCircle": ("circle_centre", "circle"),
}


def dynamic_fields(tool, stage="next"):
    """The live dimension fields for a drawing tool at a stage, as (key, label, unit)."""
    pair = DYNAMIC_TOOLS.get(tool)
    if pair is None:
        return ()
    return DYNAMIC_FIELDS[pair[0] if stage == "first" else pair[1]]


def next_field(keys, current, step=1):
    """Tab cycling over the dynamic fields: the key after `current` (wrapping)."""
    keys = list(keys)
    if not keys:
        return None
    if current not in keys:
        return keys[0] if step >= 0 else keys[-1]
    return keys[(keys.index(current) + step) % len(keys)]


# ------------------------------------------------------------------ scale to first dimension
DIMENSION_TYPES = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle")
SCALABLE_TYPES = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter")


def is_dimension(constraint_type):
    return constraint_type in DIMENSION_TYPES


def first_driving_dimension(rows, exclude=None):
    """True when no driving dimension exists yet (rows: dicts with type/driving/index).

    NX scales a freshly drawn, still-undimensioned profile to its first driving
    dimension instead of distorting the one measured curve. A reference dimension
    does not count: it does not drive the sketch."""
    return not any(r.get("driving") and is_dimension(r.get("type"))
                   for r in rows if r.get("index") != exclude)


def scale_factor(current, target):
    """The uniform factor taking a measured value to the typed one, or None.

    None when either value is unusable (zero, negative length, non-finite) or the
    factor is 1 within solver noise: scaling then would only churn geometry."""
    try:
        current, target = float(current), float(target)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(current) and math.isfinite(target)):
        return None
    if abs(current) < 1e-9 or target == 0:
        return None
    factor = abs(target) / abs(current)
    if not math.isfinite(factor) or factor <= 0 or abs(factor - 1.0) < 1e-12:
        return None
    return factor


def should_scale(rows, constraint_type, current, target, exclude=None, enabled=True):
    """(factor or None, reason) for scale-to-first-dimension on one dimension edit."""
    if not enabled:
        return None, "scale-to-first-dimension is off for this edit"
    if constraint_type not in SCALABLE_TYPES:
        return None, f"a {constraint_type} dimension does not scale the sketch"
    if not first_driving_dimension(rows, exclude=exclude):
        return None, "the sketch already has a driving dimension"
    factor = scale_factor(current, target)
    if factor is None:
        return None, "the measured value cannot be scaled to the typed value"
    return factor, "first driving dimension: the whole profile scales to it"


def scale_anchor(points, origin_held):
    """Where scaling is anchored: the sketch origin when a profile point is held
    there (so it stays put, as NX keeps it), else the profile's centroid (so the
    profile grows in place instead of drifting across the sketch)."""
    if origin_held:
        return 0.0, 0.0
    pts = [(float(x), float(y)) for x, y in points]
    if not pts:
        return 0.0, 0.0
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def scaled_point(point, anchor, factor):
    return (anchor[0] + (point[0] - anchor[0]) * factor,
            anchor[1] + (point[1] - anchor[1]) * factor)


# ------------------------------------------------------------------ Relations Browser model
# NX names for the host's constraint types (behaviour/wording parity, own text).
RELATION_NAMES = {
    "Coincident": "Coincident", "PointOnObject": "Point on Curve",
    "Horizontal": "Horizontal", "Vertical": "Vertical", "Parallel": "Parallel",
    "Perpendicular": "Perpendicular", "Tangent": "Tangent", "Equal": "Equal",
    "Symmetric": "Symmetric", "Block": "Fully Fixed", "Lock": "Fixed",
    "Distance": "Distance", "DistanceX": "Horizontal Distance",
    "DistanceY": "Vertical Distance", "Radius": "Radius", "Diameter": "Diameter",
    "Angle": "Angle", "SnellsLaw": "Snell's Law", "InternalAlignment": "Internal Alignment",
}
RELATION_FILTERS = ("all", "driving", "reference", "problems", "satisfied", "dimensions", "geometric")


def relation_name(constraint_type):
    return RELATION_NAMES.get(constraint_type, str(constraint_type))


def relation_status(row):
    """One status word: conflicting / redundant / malformed / inactive / satisfied."""
    if row.get("conflicting"):
        return "conflicting"
    if row.get("redundant") or row.get("partially_redundant"):
        return "redundant"
    if row.get("malformed"):
        return "malformed"
    if not row.get("active", True):
        return "inactive"
    return "satisfied"


def relation_label(row):
    """The browser's one-line label, e.g. 'Distance 20 mm (width) — Edge1'."""
    text = relation_name(row.get("type"))
    if is_dimension(row.get("type")) and row.get("value") is not None:
        unit = "deg" if row.get("type") == "Angle" else "mm"
        value = math.degrees(row["value"]) if unit == "deg" else row["value"]
        text += f" {value:g} {unit}"
    if row.get("name"):
        text += f" ({row['name']})"
    geos = [g for g in row.get("geos", []) if g is not None]
    if geos:
        text += " — " + ", ".join(geo_label(g) for g in geos)
    if is_dimension(row.get("type")) and not row.get("driving", True):
        text += " [reference]"
    status = relation_status(row)
    if status != "satisfied":
        text += f" [{status}]"
    return text


def geo_label(geo):
    """A curve index as the user picks it: EdgeN, the axes, ExternalEdgeN."""
    if geo == -1:
        return "X axis"
    if geo == -2:
        return "Y axis"
    if geo is not None and geo < -2:
        return f"ExternalEdge{-geo - 2}"
    return f"Edge{geo + 1}"


def filter_relations(rows, kind="all", type_name=None, curve=None, text=""):
    """Rows the browser shows for a filter, an optional type, an isolated curve,
    and a search text. Order is the sketch's constraint order (stable)."""
    out = []
    needle = (text or "").strip().lower()
    for row in rows:
        status = relation_status(row)
        if kind == "driving" and not (row.get("driving") and is_dimension(row.get("type"))):
            continue
        if kind == "reference" and not (is_dimension(row.get("type")) and not row.get("driving")):
            continue
        if kind == "problems" and status == "satisfied":
            continue
        if kind == "satisfied" and status != "satisfied":
            continue
        if kind == "dimensions" and not is_dimension(row.get("type")):
            continue
        if kind == "geometric" and is_dimension(row.get("type")):
            continue
        if type_name and relation_name(row.get("type")) != type_name:
            continue
        if curve is not None and curve not in row.get("geos", []):
            continue
        if needle and needle not in relation_label(row).lower():
            continue
        out.append(row)
    return out


def group_relations(rows):
    """[(group label, [rows])] for the browser tree: problems first (NX surfaces
    them), then driving dimensions, reference dimensions, geometric relations.
    Empty groups are omitted."""
    groups = [("Conflicting / Redundant", []), ("Driving Dimensions", []),
              ("Reference Dimensions", []), ("Geometric Relations", [])]
    for row in rows:
        if relation_status(row) in ("conflicting", "redundant", "malformed"):
            groups[0][1].append(row)
        elif is_dimension(row.get("type")):
            groups[1 if row.get("driving", True) else 2][1].append(row)
        else:
            groups[3][1].append(row)
    return [(label, items) for label, items in groups if items]


def dof_phrase(dof, fully_constrained=False, conflicting=0, redundant=0):
    """NX's status phrasing for a sketch's constraint state."""
    if conflicting:
        return f"Sketch is over-constrained: {conflicting} conflicting relation(s) to resolve"
    if fully_constrained or dof == 0:
        base = "Sketch is fully constrained"
    elif dof is None or dof < 0:
        base = "Sketch constraint status is not available from the host solver"
    else:
        base = f"Sketch is under-constrained: {dof} degree(s) of freedom remain"
    if redundant:
        base += f"; {redundant} redundant relation(s)"
    return base


# ------------------------------------------------------------------ dimension dialog
# NX measurement methods per host constraint type; the dialog offers the methods
# the picked geometry can convert between (host converts in one undo step).
METHODS = {
    "Distance": (("point_to_point", "Point to Point"), ("horizontal", "Horizontal"),
                 ("vertical", "Vertical")),
    "DistanceX": (("horizontal", "Horizontal"), ("point_to_point", "Point to Point"),
                  ("vertical", "Vertical")),
    "DistanceY": (("vertical", "Vertical"), ("point_to_point", "Point to Point"),
                  ("horizontal", "Horizontal")),
    "Radius": (("radius", "Radius"), ("diameter", "Diameter")),
    "Diameter": (("diameter", "Diameter"), ("radius", "Radius")),
    "Angle": (("angle", "Angle"),),
}
METHOD_TYPE = {"point_to_point": "Distance", "horizontal": "DistanceX",
               "vertical": "DistanceY", "radius": "Radius", "diameter": "Diameter",
               "angle": "Angle"}
TOLERANCE_TYPES = (("none", "None"), ("symmetric", "Symmetric (±)"),
                   ("bilateral", "Bilateral (+ / −)"), ("unilateral", "Unilateral"),
                   ("limit", "Limit (min / max)"))
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def method_of(constraint_type):
    return {"Distance": "point_to_point", "DistanceX": "horizontal",
            "DistanceY": "vertical", "Radius": "radius", "Diameter": "diameter",
            "Angle": "angle"}.get(constraint_type)


def scaled_expression(expression, factor):
    """A radius formula as a diameter one (factor 2) or back (0.5), without nesting."""
    text = expression.strip()
    undo = r"\((.*)\) / 2" if factor == 2 else r"2 \* \((.*)\)"
    match = re.fullmatch(undo, text)
    if match:
        return match.group(1)
    return f"2 * ({text})" if factor == 2 else f"({text}) / 2"


def validate_dimension(values):
    """Problems with a dimension-dialog edit, [] when it can apply.

    values: {type, value, driving, tolerance_type, upper, lower, name, expression}.
    A reference dimension cannot carry an expression that drives it (NX refuses
    the combination rather than silently ignoring one half)."""
    problems = []
    ctype = values.get("type")
    if ctype not in DIMENSION_TYPES:
        problems.append(f"{ctype!r} is not a dimension the dialog can edit")
    expression = (values.get("expression") or "").strip()
    value = values.get("value")
    if not expression:
        if value is None or not math.isfinite(float(value)):
            problems.append("enter a value or an expression")
        elif ctype in ("Distance", "Radius", "Diameter") and float(value) <= 0:
            problems.append("the value must be greater than zero")
    if expression and not values.get("driving", True):
        problems.append("a reference dimension cannot be driven by an expression; "
                        "make it driving or clear the expression")
    name = (values.get("name") or "").strip()
    if name and not _NAME_RE.match(name):
        problems.append("the name must start with a letter or underscore and hold "
                        "letters, digits and underscores")
    tol = values.get("tolerance_type") or "none"
    if tol not in dict(TOLERANCE_TYPES):
        problems.append(f"unknown tolerance type {tol!r}")
    elif tol != "none":
        upper, lower = values.get("upper"), values.get("lower")
        if tol == "symmetric":
            if upper is None or float(upper) < 0:
                problems.append("a symmetric tolerance needs a non-negative ± value")
        elif tol == "limit":
            if upper is None or lower is None or float(upper) < float(lower):
                problems.append("limit tolerance needs max ≥ min")
        else:
            if upper is None or lower is None:
                problems.append("enter both tolerance deviations")
            elif tol == "unilateral" and float(upper) * float(lower) < 0:
                problems.append("a unilateral tolerance deviates to one side only")
    return problems


def tolerance_text(values):
    """The tolerance as NX writes it beside the value, '' for none."""
    tol = values.get("tolerance_type") or "none"
    upper, lower = values.get("upper"), values.get("lower")
    if tol == "none" or upper is None:
        return ""
    if tol == "symmetric":
        return f"±{float(upper):g}"
    if lower is None:
        return ""
    if tol == "limit":
        return f"{float(lower):g} … {float(upper):g}"
    return f"+{float(upper):g} / {float(lower):g}"


def rapid_dimension_spec(picks):
    """What Rapid Dimension makes from picks: [(geo, kind)] -> (constraint spec
    head, method) or (None, reason). kind: 'line', 'circle', 'arc', 'point'.

    NX infers: a line its length, a circle/arc its diameter, two points their
    distance, a point and a line the point-to-line distance."""
    picks = list(picks)
    if len(picks) == 1:
        geo, kind = picks[0]
        if kind == "line":
            return ("Distance", geo), "point_to_point"
        if kind in ("circle", "arc"):
            return ("Diameter", geo), "diameter"
        return None, "Rapid Dimension takes a line, a circle or arc, two points, or a point and a line"
    if len(picks) == 2:
        (g1, k1), (g2, k2) = picks
        if k1 == "point" and k2 == "point":
            return ("Distance", g1[0], g1[1], g2[0], g2[1]), "point_to_point"
        if {k1, k2} == {"point", "line"}:
            point, line = (g1, g2) if k1 == "point" else (g2, g1)
            return ("Distance", point[0], point[1], line), "point_to_point"
        if k1 == "line" and k2 == "line":
            return ("Angle", g1, g2), "angle"
        return None, "Rapid Dimension cannot dimension that pair; pick a line, circle, two points, or point and line"
    return None, "Rapid Dimension takes one curve, two points, or a point and a line"


# ------------------------------------------------------------------ inference settings
INFERENCE_KINDS = (
    ("coincident", "Coincident", ("Coincident",)),
    ("point_on_curve", "Point on Curve", ("PointOnObject",)),
    ("tangent", "Tangent", ("Tangent",)),
    ("horizontal_vertical", "Horizontal / Vertical", ("Horizontal", "Vertical")),
    ("parallel", "Parallel", ("Parallel",)),
    ("perpendicular", "Perpendicular", ("Perpendicular",)),
    ("equal", "Equal Length / Radius", ("Equal",)),
    ("symmetric", "Symmetric / Midpoint", ("Symmetric",)),
)
INFERENCE_DEFAULTS = {key: True for key, _label, _types in INFERENCE_KINDS}
_TYPE_TO_INFERENCE = {t: key for key, _label, types in INFERENCE_KINDS for t in types}


def normalize_inference(settings):
    """A complete inference-settings dict from a stored (possibly partial) one."""
    out = dict(INFERENCE_DEFAULTS)
    if isinstance(settings, dict):
        for key in out:
            if isinstance(settings.get(key), bool):
                out[key] = settings[key]
    return out


def inference_allows(constraint_type, settings):
    """Whether an inferred constraint of this type may be created.

    Types with no inference toggle (dimensions the user typed, Block/Lock) are
    never inferred, so they are always allowed through this gate."""
    key = _TYPE_TO_INFERENCE.get(constraint_type)
    if key is None:
        return True
    return normalize_inference(settings)[key]


def filter_inferred(constraint_types, settings):
    """(kept, dropped) type lists for a batch of inferred constraints."""
    kept, dropped = [], []
    for ctype in constraint_types:
        (kept if inference_allows(ctype, settings) else dropped).append(ctype)
    return kept, dropped


# ------------------------------------------------------------------ Project Curve
def project_defining_default():
    """NX projects as reference geometry; defining is the explicit option."""
    return False


# ------------------------------------------------------------------ Pattern Curve layouts
def rectangular_transforms(columns, rows, dx, dy):
    """[(dx, dy, angle_deg, centre)] for a rectangular layout, original excluded."""
    out = []
    for r in range(int(rows)):
        for c in range(int(columns)):
            if c == 0 and r == 0:
                continue
            out.append((c * float(dx), r * float(dy), 0.0, (0.0, 0.0)))
    return out


def circular_transforms(count, total_angle=360.0, spacing=None, centre=(0.0, 0.0)):
    """Circular layout: `count` instances including the original.

    With `spacing` (angle between copies) copies sit at spacing, 2·spacing, …;
    otherwise they divide `total_angle` evenly (360° closes the ring without a
    duplicate on the original)."""
    count = int(count)
    if count < 2:
        return []
    if spacing is not None:
        angles = [float(spacing) * i for i in range(1, count)]
    elif abs(float(total_angle) % 360.0) < 1e-9 and float(total_angle) != 0:
        angles = [float(total_angle) * i / count for i in range(1, count)]
    else:
        angles = [float(total_angle) * i / (count - 1) for i in range(1, count)]
    return [(0.0, 0.0, a, (float(centre[0]), float(centre[1]))) for a in angles]


def parse_general_points(text):
    """General layout point set: 'x,y; x,y; …' (also newline separated) ->
    [(x, y)], the offsets copies are placed at. Raises ValueError with the
    offending entry named."""
    points = []
    for entry in re.split(r"[;\n]+", text or ""):
        entry = entry.strip()
        if not entry:
            continue
        parts = [p.strip() for p in entry.split(",")]
        if len(parts) != 2:
            raise ValueError(f"general layout point {entry!r} is not 'x,y'")
        try:
            points.append((float(parts[0]), float(parts[1])))
        except ValueError:
            raise ValueError(f"general layout point {entry!r} holds a non-number") from None
    return points


def general_transforms(points):
    return [(float(x), float(y), 0.0, (0.0, 0.0)) for x, y in points
            if abs(float(x)) > 1e-12 or abs(float(y)) > 1e-12]


def pattern_transforms(layout, params):
    """(transforms, problems) for a Pattern Curve dialog edit."""
    problems = []
    if layout == "rectangular":
        cols, rows = int(params.get("columns", 1)), int(params.get("rows", 1))
        if cols < 1 or rows < 1 or cols * rows < 2:
            problems.append("a rectangular pattern needs at least two instances")
        if cols > 1 and not params.get("dx"):
            problems.append("enter the column spacing")
        if rows > 1 and not params.get("dy"):
            problems.append("enter the row spacing")
        transforms = rectangular_transforms(cols, rows, params.get("dx", 0), params.get("dy", 0))
    elif layout == "circular":
        count = int(params.get("count", 1))
        if count < 2:
            problems.append("a circular pattern needs at least two instances")
        if params.get("spacing") is not None and not params.get("spacing"):
            problems.append("enter the angle between copies, or clear it to divide the total angle")
        transforms = circular_transforms(count, params.get("total_angle", 360.0),
                                         params.get("spacing"), params.get("centre", (0.0, 0.0)))
    elif layout == "general":
        try:
            points = parse_general_points(params.get("points", ""))
        except ValueError as e:
            points, problems = [], [str(e)]
        transforms = general_transforms(points)
        if not transforms and not problems:
            problems.append("enter at least one general-layout point other than 0,0, as 'x,y; x,y'")
    else:
        transforms, problems = [], [f"unknown pattern layout {layout!r}"]
    return transforms, problems


NOT_OFFERED = (
    "Not offered: NX's found/persistent/relaxed relation model (relations here are "
    "the host solver's explicit constraints); inference preview glyphs while drawing; "
    "host-tool inference NXStyle does not control (the host's own auto-constraints "
    "inside a clicked Profile segment and its snap inference); general region "
    "picking across intersecting curves (a projected curve can be copied as a "
    "defining region boundary and trimmed to, see Project Curve); intersection/"
    "silhouette associativity options for projected curves; Constant Length/Angle, "
    "Point on String, Uniform/Non-Uniform Scale and Slope relations.",
)


def not_offered_note():
    return " ".join(NOT_OFFERED)
