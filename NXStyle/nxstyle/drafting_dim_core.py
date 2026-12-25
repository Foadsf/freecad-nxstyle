# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Drafting dimensioning decisions, without FreeCAD (tranche 7).

The dimension dialog, ordinate/chain/baseline sets, the parts list and its
balloons, auxiliary/revolved view directions, drafting preferences and hole
callouts all decide things that do not need the host: which method a pick
means, what a tolerance type stores, where set members sit and what they
measure, how components group into parts-list rows and balloon numbers, and
what a callout says. Those decisions live here so unit tests can falsify
them headless; drafting_host.py writes them onto TechDraw objects and
drafting_dim_ui.py is the Block UI surface.

Honesty rules, from the parity programme: a host limit is named, never
faked with a dead control (NOT_OFFERED). Measured on FreeCAD 1.1.4:

- A TechDraw dimension is reference-only: it follows the model, it cannot
  drive it. NX Feature Parameters (driving dimensions on the drawing) are
  therefore BLOCKED, and the dialog's Driving/Reference choice is a
  presentation (reference dimensions are parenthesised), named as such.
- Decimals in the rendered text follow the host Units preference; the
  dialog's decimal count is stored in the dimension's FormatSpec
  (``%.3w``) and in NX metadata, and is what a later edit reopens with.
- Bilateral tolerances render stacked (+0.10 / -0.05) from the host's
  Over/UnderTolerance; a stacked *limit* display (max over min) has no
  host rendering, so Limit stores the same host tolerances plus metadata
  and the dialog says so.
"""

import json
import math
import re

from . import drafting_core as _dc

# ------------------------------------------------------------------ methods
# key, NX label, host DrawViewDimension Type (None: composed by the host layer)
METHODS = [
    ("linear", "Linear", "Distance"),
    ("horizontal", "Horizontal", "DistanceX"),
    ("vertical", "Vertical", "DistanceY"),
    ("angular", "Angular", "Angle"),
    ("radial", "Radial", "Radius"),
    ("diameter", "Diameter", "Diameter"),
    ("chamfer", "Chamfer", None),      # leg dimension + angle suffix (host layer)
]
METHOD_LABELS = {k: label for k, label, _t in METHODS}
HOST_TYPE = {k: t for k, _l, t in METHODS}
# picks each method needs, in dialog wording: (kind, count) kinds are
# 'point' (vertex or arc centre), 'edge', 'circle' (arc/circle edge)
METHOD_PICKS = {
    "linear": (("point", 2),),
    "horizontal": (("point", 2),),
    "vertical": (("point", 2),),
    "angular": (("edge", 2),),          # or three points (host Angle3Pt)
    "radial": (("circle", 1),),
    "diameter": (("circle", 1),),
    "chamfer": (("edge", 1),),
}

TOLERANCE_TYPES = [
    ("none", "None"),
    ("symmetric", "Symmetric (±)"),
    ("bilateral", "Bilateral (+ / −)"),
    ("limit", "Limit (max / min)"),
]
PRESENTATIONS = [
    ("driving", "Driving"),
    ("reference", "Reference"),
    ("basic", "Basic"),
]

NOT_OFFERED = [
    ("Feature Parameters (driving dimensions on the drawing)",
     "TechDraw dimensions are reference-only: they follow the model and cannot drive it; "
     "Driving here is the unparenthesised presentation, not a model-driving dimension"),
    ("stacked limit display (max over min)",
     "the host renders bilateral tolerances stacked, not limits; Limit stores the host "
     "tolerances and the limit values as metadata"),
    ("per-dimension decimal rendering",
     "rendered decimals follow the host Units preference; the dialog count is stored in "
     "FormatSpec and metadata and reopens in the dialog"),
    ("arc length / thickness dimensions",
     "no host dimension type measures them associatively"),
    ("ordinate text without a dimension line",
     "an ordinate member is a host horizontal/vertical dimension placed at the ordinate "
     "line; the host still draws its dimension line and arrows"),
]

DEFAULTS = {
    "method": "linear",
    "tolerance_type": "none",
    "upper": 0.1,                 # + deviation (symmetric: the ± value)
    "lower": -0.1,                # − deviation, signed (bilateral/limit)
    "decimals": 2,
    "prefix": "",
    "suffix": "",
    "presentation": "driving",
    "show_units": False,
}


def merged(params=None, remembered=None):
    out = dict(DEFAULTS)
    for source in (remembered, params):
        if source:
            out.update({k: v for k, v in source.items() if k in DEFAULTS})
    return out


def validate(params):
    """Problems with a dimension parameter set, in dialog order."""
    p = merged(params)
    problems = []
    if p["method"] not in METHOD_LABELS:
        problems.append(f"unknown dimension method {p['method']!r}")
    if p["tolerance_type"] not in dict(TOLERANCE_TYPES):
        problems.append(f"unknown tolerance type {p['tolerance_type']!r}")
    if p["presentation"] not in dict(PRESENTATIONS):
        problems.append(f"unknown presentation {p['presentation']!r}")
    dec = p["decimals"]
    if not isinstance(dec, int) or isinstance(dec, bool) or not 0 <= dec <= 6:
        problems.append("Decimals must be a whole number from 0 to 6")
    for key, label in (("upper", "Upper deviation"), ("lower", "Lower deviation")):
        v = p[key]
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            problems.append(f"{label} must be a number")
    if p["tolerance_type"] == "symmetric" and isinstance(p["upper"], (int, float)) and p["upper"] < 0:
        problems.append("Symmetric tolerance must not be negative")
    if p["tolerance_type"] in ("bilateral", "limit"):
        up, lo = p["upper"], p["lower"]
        if isinstance(up, (int, float)) and isinstance(lo, (int, float)) and up < lo:
            problems.append("Upper deviation must not be below the lower deviation")
    if p["presentation"] == "basic" and p["tolerance_type"] != "none":
        problems.append("a Basic (theoretically exact) dimension carries no tolerance")
    for key in ("prefix", "suffix"):
        if "%" in str(p[key]):
            problems.append(f"{key.capitalize()} must not contain % (the host format escape)")
    return problems


# the sign a radial or diameter dimension shows before its value (ASME Y14.5, ISO 129-1)
METHOD_SYMBOL = {"radial": "R", "diameter": "⌀"}


def format_spec(params):
    """The host FormatSpec for a parameter set: prefix, sign, value, suffix.

    A FormatSpec replaces the text TechDraw would write, its R or ⌀ included,
    so the sign is written here; a prefix that already ends with it is left
    alone. A reference dimension is parenthesised (NX/ASME presentation); the
    parentheses wrap the whole text, prefix included.
    """
    p = merged(params)
    sign = METHOD_SYMBOL.get(p["method"], "")
    if p["prefix"].rstrip().endswith(sign):
        sign = ""
    body = f"{p['prefix']}{sign}%.{int(p['decimals'])}w{p['suffix']}"
    if p["presentation"] == "reference":
        body = f"({body})"
    return body


_FORMAT_RE = re.compile(r"^(\()?([^\%]*)\%\.(\d)w([^\%]*?)(\))?$")


def parse_format_spec(spec):
    """(prefix, decimals, suffix, reference) from a FormatSpec we wrote, else None."""
    m = _FORMAT_RE.match(spec or "")
    if not m:
        return None
    prefix, decimals, suffix = m.group(2), int(m.group(3)), m.group(4)
    reference = bool(m.group(1) and m.group(5))
    if not reference:               # a bracket of the prefix's or suffix's own, as in " (TYP)"
        prefix, suffix = (m.group(1) or "") + prefix, suffix + (m.group(5) or "")
    elif suffix.endswith(")"):
        suffix = suffix[:-1]
    return prefix, decimals, suffix, reference


def tolerance_host_values(params):
    """(OverTolerance, UnderTolerance, EqualTolerance) for the host dimension.

    Symmetric stores ±upper as an equal tolerance; bilateral and limit store
    the signed deviations (the host renders them stacked); none zeroes both.
    """
    p = merged(params)
    kind = p["tolerance_type"]
    if kind == "symmetric":
        return float(p["upper"]), float(-p["upper"]), True
    if kind in ("bilateral", "limit"):
        return float(p["upper"]), float(p["lower"]), False
    return 0.0, 0.0, True


def tolerance_text(params, nominal=None):
    """The tolerance as the dialog states it ('' when none)."""
    p = merged(params)
    dec = int(p["decimals"]) if isinstance(p["decimals"], int) else 2
    kind = p["tolerance_type"]
    if kind == "symmetric":
        return f"±{p['upper']:.{dec}f}"
    if kind == "bilateral":
        return f"{p['upper']:+.{dec}f} / {p['lower']:+.{dec}f}"
    if kind == "limit":
        if nominal is None:
            return f"limits {p['upper']:+.{dec}f} / {p['lower']:+.{dec}f} from nominal"
        return f"{nominal + p['upper']:.{dec}f} / {nominal + p['lower']:.{dec}f}"
    return ""


def infer_method(picks):
    """The Rapid Dimension method for a pick list, or None.

    picks: dicts with kind 'point' / 'edge' / 'circle'. One circle is a
    diameter (NX Rapid Dimension's choice), two points linear, two edges
    or three points angular, one straight edge its length (linear between
    its endpoints, resolved by the host layer).
    """
    kinds = [p.get("kind") for p in picks]
    if kinds == ["circle"]:
        return "diameter"
    if kinds == ["point", "point"]:
        return "linear"
    if kinds == ["edge", "edge"] or kinds == ["point", "point", "point"]:
        return "angular"
    if kinds == ["edge"]:
        return "linear"
    return None


def chamfer_leg(p0, p1):
    """(host type, leg length, angle degrees) for a chamfer edge in view coords.

    The dimension measures the longer leg (DistanceX or DistanceY between
    the chamfer endpoints); the angle to that leg's axis rides in the
    suffix, as NX's chamfer callout states it (``2.00 x 45°``).
    """
    dx, dy = abs(p1[0] - p0[0]), abs(p1[1] - p0[1])
    if dx < 1e-12 and dy < 1e-12:
        raise ValueError("chamfer edge has no length in the view")
    if dx >= dy:
        return "DistanceX", dx, math.degrees(math.atan2(dy, dx))
    return "DistanceY", dy, math.degrees(math.atan2(dx, dy))


# ------------------------------------------------------- dimension sets
# A set member is measured from view-plane points (mm, paper axes, unscaled).
# Ordinate: every point from the datum origin along one axis.
# Baseline: every point from the first point, dimensions stacked.
# Chain: consecutive points, dimensions in a row.
SET_KINDS = [
    ("ordinate", "Ordinate"),
    ("baseline", "Baseline"),
    ("chain", "Chain"),
]
SET_AXES = [("horizontal", "Horizontal"), ("vertical", "Vertical")]


def set_members(kind, axis, points):
    """[(from_index, to_index, value)] for a set over points [(x, y), ...].

    points[0] is the datum origin (ordinate) / baseline origin; chain uses
    consecutive pairs. Values are signed along the axis for ordinate (NX
    ordinate dimensions carry the sign of the offset) and absolute
    distances for baseline/chain, matching what the host dimension
    between the two points measures.
    """
    if kind not in dict(SET_KINDS):
        raise ValueError(f"unknown dimension set {kind!r}")
    if axis not in dict(SET_AXES):
        raise ValueError(f"unknown set axis {axis!r}")
    if len(points) < 2:
        raise ValueError("a dimension set needs an origin and at least one point")
    c = 0 if axis == "horizontal" else 1
    out = []
    if kind in ("ordinate", "baseline"):
        for i in range(1, len(points)):
            v = points[i][c] - points[0][c]
            out.append((0, i, v if kind == "ordinate" else abs(v)))
    else:
        for i in range(1, len(points)):
            out.append((i - 1, i, abs(points[i][c] - points[i - 1][c])))
    return out


def set_host_type(axis):
    return "DistanceX" if axis == "horizontal" else "DistanceY"


def set_member_offset(kind, axis, index, gap=10.0):
    """Paper offset (dx, dy) of member `index`'s text from its point.

    Ordinate texts sit on one ordinate line beyond the points; baseline
    members stack one gap apart so their dimension lines do not collide;
    chain members share one line. The host layer adds the view position.
    """
    if kind == "ordinate":
        return (0.0, gap) if axis == "horizontal" else (gap, 0.0)
    if kind == "baseline":
        step = gap * (index + 1)
        return (0.0, step) if axis == "horizontal" else (step, 0.0)
    return (0.0, gap) if axis == "horizontal" else (gap, 0.0)


# ------------------------------------------------------- parts list
# A component row: {name, label, source (identity key), qty, material, note}
# Rows group by source identity: the same part used N times is one row with
# quantity N, as NX's parts list counts it. Numbering is by first use.
def parts_list_rows(components):
    """Grouped, numbered parts-list rows from component dicts.

    Each component: {name, label, source, material, note, qty?}. A
    component that is itself a pattern carries qty>1. Suppressed
    components are the caller's to filter (they are not in the drawing).
    Returns rows [{item, name(s), label, source, qty, material, note}]
    in first-use order, item numbered from 1.
    """
    rows = []
    by_source = {}
    for comp in components:
        source = comp.get("source") or comp.get("name")
        qty = int(comp.get("qty") or 1)
        if source in by_source:
            row = by_source[source]
            row["qty"] += qty
            row["names"].append(comp.get("name"))
            continue
        row = {"item": len(rows) + 1, "names": [comp.get("name")],
               "label": comp.get("label") or comp.get("name") or "",
               "source": source, "qty": qty,
               "material": comp.get("material") or "",
               "note": comp.get("note") or ""}
        by_source[source] = row
        rows.append(row)
    return rows


def renumber(rows, order):
    """Rows reordered by source keys in `order`, items renumbered 1..n.

    Sources missing from `order` keep their relative order at the end;
    unknown keys in `order` are ignored. Balloon numbers follow the row's
    item, so renumbering the list renumbers the balloons (host layer).
    """
    rank = {source: i for i, source in enumerate(order)}
    out = sorted(rows, key=lambda r: rank.get(r["source"], len(order) + r["item"]))
    for i, row in enumerate(out):
        row = dict(row)
        row["item"] = i + 1
        out[i] = row
    return out


def keep_order(rows, previous):
    """`rows` in the order of an earlier list (its rows as JSON text), new
    parts at the end: regenerating keeps the user's reordering."""
    try:
        order = [r["source"] for r in json.loads(previous or "[]")]
    except (ValueError, TypeError, KeyError):
        order = []
    return renumber(rows, order)


def balloon_number(rows, source):
    """The balloon text for a component source, or None if not listed."""
    for row in rows:
        if row["source"] == source:
            return str(row["item"])
    return None


PARTS_LIST_COLUMNS = ["Item", "Qty", "Part Name", "Material", "Note"]


def parts_list_table(rows):
    """The table as cell rows (header first), for the sheet's table object."""
    table = [list(PARTS_LIST_COLUMNS)]
    for r in rows:
        table.append([str(r["item"]), str(r["qty"]), r["label"], r["material"], r["note"]])
    return table


# ------------------------------------------------------- preferences
STANDARDS = [
    ("ISO", "ISO"),
    ("ASME", "ASME"),
    ("JIS", "JIS"),
    ("DIN", "DIN"),
]
# What each standard defaults to. Projection: ISO/DIN/JIS first angle,
# ASME third. Host dimension style: the ViewObject StandardAndStyle enum
# measured on 1.1.4; JIS/DIN have no host style and use the ISO one,
# named in the dialog rather than pretended.
STANDARD_DEFAULTS = {
    "ISO": {"projection": "First angle", "host_style": "ISO Oriented"},
    "ASME": {"projection": "Third angle", "host_style": "ASME Inlined"},
    "JIS": {"projection": "First angle", "host_style": "ISO Oriented"},
    "DIN": {"projection": "First angle", "host_style": "ISO Oriented"},
}
ARROW_STYLES = [
    ("filled", "Filled Arrow", "Filled arrow"),
    ("open", "Open Arrow", "Open arrow"),
    ("tick", "Tick (oblique)", "Tick"),
    ("dot", "Dot", "Dot"),
    ("none", "None", "None"),
]
PREF_DEFAULTS = {
    "standard": "ISO",
    "projection": "First angle",
    "decimals": 2,
    "tolerance_type": "none",
    "text_height": 3.5,
    "arrow_style": "filled",
    "arrow_size": 3.5,
}


def normalize_prefs(prefs=None):
    """PREF_DEFAULTS with known, sane values from prefs overlaid."""
    out = dict(PREF_DEFAULTS)
    if isinstance(prefs, dict):
        for k, v in prefs.items():
            if k in out and v is not None:
                out[k] = v
    if out["standard"] not in STANDARD_DEFAULTS:
        out["standard"] = "ISO"
    if out["projection"] not in ("First angle", "Third angle"):
        out["projection"] = STANDARD_DEFAULTS[out["standard"]]["projection"]
    if out["arrow_style"] not in {k for k, _l, _h in ARROW_STYLES}:
        out["arrow_style"] = "filled"
    if out["tolerance_type"] not in dict(TOLERANCE_TYPES):
        out["tolerance_type"] = "none"
    try:
        out["decimals"] = min(6, max(0, int(out["decimals"])))
    except (TypeError, ValueError):
        out["decimals"] = 2
    for key in ("text_height", "arrow_size"):
        try:
            out[key] = float(out[key])
            if not 0.5 <= out[key] <= 50.0:
                out[key] = PREF_DEFAULTS[key]
        except (TypeError, ValueError):
            out[key] = PREF_DEFAULTS[key]
    return out


def prefs_for_standard(standard, prefs=None):
    """Preferences when the standard changes: projection follows the
    standard unless the user set it explicitly in prefs."""
    out = normalize_prefs(prefs)
    out["standard"] = standard if standard in STANDARD_DEFAULTS else "ISO"
    if not (isinstance(prefs, dict) and prefs.get("projection")):
        out["projection"] = STANDARD_DEFAULTS[out["standard"]]["projection"]
    return out


def effective_prefs(profile=None, sheet=None):
    """Sheet override over profile over defaults (both may be partial)."""
    out = normalize_prefs(profile)
    if isinstance(sheet, dict):
        merged_sheet = dict(out)
        merged_sheet.update({k: v for k, v in sheet.items() if k in PREF_DEFAULTS and v is not None})
        out = normalize_prefs(merged_sheet)
    return out


def host_arrow_style(prefs):
    key = normalize_prefs(prefs)["arrow_style"]
    return next(h for k, _l, h in ARROW_STYLES if k == key)


def host_dimension_style(prefs):
    return STANDARD_DEFAULTS[normalize_prefs(prefs)["standard"]]["host_style"]


def dimension_defaults(prefs):
    """Dimension dialog defaults seeded from drafting preferences."""
    p = normalize_prefs(prefs)
    return {"decimals": p["decimals"], "tolerance_type": p["tolerance_type"]}


# ------------------------------------------------------- auxiliary / revolved
def auxiliary_direction(parent_direction, parent_xdirection, edge_paper_dir, edge_offset=(0.0, 0.0)):
    """(Direction, XDirection) of an auxiliary view for an inclined edge.

    NX's auxiliary view looks normal to the inclined face/edge: the edge
    appears at true length and the face in true shape. The edge's model
    direction is its paper direction turned back through the parent view's
    axes; the auxiliary viewer sits in the parent's paper plane,
    perpendicular to the edge, and the edge direction becomes the new
    paper x. edge_offset is the edge's middle from the view's centre (paper): the viewer stands on that
    side of the part, whichever way round the edge's two ends come. Returns None for a degenerate (zero)
    edge direction.
    """
    x, y, d = _dc.paper_axes(tuple(parent_direction), tuple(parent_xdirection))
    ex, ey = edge_paper_dir
    n = math.hypot(ex, ey)
    if n < 1e-12:
        return None
    ex, ey = ex / n, ey / n
    if ex < -1e-9 or (abs(ex) <= 1e-9 and ey < 0):
        ex, ey = -ex, -ey
    edge_model = _dc.add(_dc.scale(x, ex), _dc.scale(y, ey))
    # viewer direction: parent paper direction perpendicular to the edge
    view_dir = _dc.add(_dc.scale(x, -ey), _dc.scale(y, ex))
    if edge_offset[1] * ex - edge_offset[0] * ey < -1e-9:       # the edge is on the other side
        view_dir = _dc.scale(view_dir, -1)
    return _dc.unit(view_dir), _dc.unit(edge_model)


def revolved_section(parent_direction, parent_xdirection, axis_paper_dir):
    """(SectionNormal, Direction, XDirection) for a revolved section view.

    The section plane contains the axis (its normal is the parent paper
    direction perpendicular to the axis) and the cut is viewed along that
    normal, with the axis as paper x: features on the axis's radial plane
    appear revolved into the plane of the section, as NX draws them. The
    host cut is a planar section; a feature off that plane is cut where
    the plane meets it, not revolved from its own angular position —
    named in the dialog.
    """
    got = auxiliary_direction(parent_direction, parent_xdirection, axis_paper_dir)
    if got is None:
        return None
    direction, xdirection = got
    return direction, direction, xdirection


# ------------------------------------------------------- hole callouts
# FreeCAD 1.1's screw-standard cuts, by the kind its Resources/Hole tables give them
_COUNTERSINK_STANDARDS = ("ISO 10642", "ISO 2009", "ISO 7046")
_COUNTERBORE_STANDARDS = ("DIN 7984", "ISO 4762", "ISO 12474", "ISO 14583")
def hole_callout_lines(params, count=1):
    """Callout text lines from hole_core params (diameter/depth/thread).

    ``Ø6.00 ↧12.00`` for a plain hole, ``M6x1.0 ↧12.00`` style thread
    spec when threaded (the host thread size carries the pitch in its
    name only for some tables, so the size is stated as the host names
    it), counterbore/countersink on a second line. Through-all depth is
    stated, not measured.
    """
    p = params or {}
    dec = 2
    prefix = f"{count}X " if count and count > 1 else ""
    if p.get("threaded") and p.get("thread_size"):
        head = f"{prefix}{p['thread_size']}"
        if p.get("thread_class"):
            head += f" {p['thread_class']}"
    else:
        head = f"{prefix}Ø{float(p.get('diameter') or 0):.{dec}f}"
    if p.get("depth_type") == "through_all":
        head += " THRU"
    elif p.get("depth"):
        head += f" ↧{float(p['depth']):.{dec}f}"
    lines = [head]
    form = p.get("form")
    cut = p.get("cut_type")
    if form in ("standard", "tapered") and cut not in (None, "", "None"):
        # a screw-standard cut (or any cut on a tapered hole) is named by its type
        name = str(cut)
        if name == "Countersink" or name.startswith(_COUNTERSINK_STANDARDS):
            lines.append(f"⌵ Ø{float(p.get('cut_diameter') or 0):.{dec}f} x "
                         f"{float(p.get('countersink_angle') or 0):.0f}°")
        else:
            mark = "⌴" if name in ("Counterbore", "Counterdrill") or name.startswith(_COUNTERBORE_STANDARDS) \
                else name
            lines.append(f"{mark} Ø{float(p.get('cut_diameter') or 0):.{dec}f} "
                         f"↧{float(p.get('cut_depth') or 0):.{dec}f}")
    if form == "counterbore" and p.get("cut_diameter"):
        lines.append(f"⌴ Ø{float(p['cut_diameter']):.{dec}f} ↧{float(p.get('cut_depth') or 0):.{dec}f}")
    elif form == "countersink" and p.get("cut_diameter"):
        lines.append(f"⌵ Ø{float(p['cut_diameter']):.{dec}f} x {float(p.get('countersink_angle') or 0):.0f}°")
    elif form == "counterdrill" and p.get("cut_diameter"):
        lines.append(f"⌴ Ø{float(p['cut_diameter']):.{dec}f} ↧{float(p.get('cut_depth') or 0):.{dec}f}")
    if form == "tapered" and p.get("tapered_angle"):
        lines.append(f"Taper {float(p['tapered_angle']):.1f}°")
    return lines


def not_offered_note():
    return "Not offered: " + "; ".join(f"{name} ({why})" for name, why in NOT_OFFERED)
