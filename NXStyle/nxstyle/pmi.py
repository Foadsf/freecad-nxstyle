# SPDX-License-Identifier: LGPL-2.1-or-later
"""Product and Manufacturing Information (PMI): the semantic part (no FreeCAD needed).

A PMI annotation is a dict, as stored in the model (see pmi_ui) and in a release package:

  id            unique name of the annotation in its part
  kind          "dimension", "fcf" (geometrical tolerance frame), "datum" (datum feature); "note" and
                "centerline" carry only text: they are no characteristic, have no checks and no AP242 form
  feature       what it is attached to, e.g. "Body:Face7" (one string, or two joined by " | ")
  feature_type  "plane", "hole" (internal cylinder), "pin" (external cylinder), "width" (two
                opposed planes: a slot or a tab), or "other"
  dimension:    dim_type ("distance", "diameter", "radius", "angle", "coordinate"), nominal, plus, minus;
                a coordinate dimension also has axis ("X"/"Y"/"Z") and origin (what the coordinate is
                measured from); an angle is between two faces or edges, in degrees
                (deviations as magnitudes), fit (an ISO 286 tolerance class such as "H7"; it
                gives the deviations), envelope (ISO 14405 (E)), basic (theoretically exact),
                count (4 for "4X")
  fcf:          characteristic (a key of gdt.SYMBOLS), tolerance, diameter (Ø zone),
                modifier ("", "MMC", "LMC"), datums [[letter, modifier], ...]; a two-row frame also
                has lower {tolerance, modifier, datums} and frame "composite" (ASME Y14.5 composite:
                the lower row, FRTZF, refines the spacing of the pattern and its orientation to the
                datums it repeats, never their location) or "single" (two single-segment frames: the
                lower row's datums locate as well as orient)
  datum:        letter
  datum_target: letter, target (its number: A1 is letter A, target 1), target_type ("point", "line" or
                "area"), target_shape ("circle"/"rectangle" for an area), size (the area's diameter, or
                its width; length its other side), movable (the simulator adjusts to the part instead of
                the part seating on a fixed target), location (x, y, z) of the target on the model
  surface_texture: parameter ("Ra"/"Rz"), value (µm, the upper limit), lower (µm, 0 = none), cutoff
                (mm, 0 = default), lay ("", "=", "X", "M", "C", "R", "P"), process (e.g. "ground")
  weld:         weld_type ("fillet", "square", "V", "bevel", "U", "J", "plug", "spot", "seam"),
                size (leg or groove depth, mm), length (mm, 0 = all along), pitch (mm, intermittent
                welds: length-pitch), contour ("", "flush", "convex", "concave"), finish ("", "ground",
                "machined", "chipped"), other_side (the same weld on the other side of the joint)
  edge_condition: edge ("external"/"internal"), condition ("sharp", "broken", "chamfer", "rounded",
                "burr-free", "undercut"), size_min, size_max (mm; the chamfer leg or radius range)
  fcf modifiers beyond material condition: modifiers (a list drawn from "P" projected tolerance zone
                with projected_height mm, "F" free state, "T" tangent plane, "CZ" combined zone,
                "SZ" separate zones, "UZ" unequally disposed zone with unequal_offset mm); a datum
                reference may carry a third element "T": datum translation (the datum feature
                simulator may translate, ASME Y14.5)
  number        characteristic number for inspection (set by number())
  uncertainty   expanded measurement uncertainty U (k = 2) of the method that checks it, mm (optional:
                the inspection plan then gives the TUR and the ISO 14253-1 acceptance limits; msa.py)
  valid         False when it could not be measured from its faces at the last recompute (a face gone or
                of the wrong kind); "invalid" says why. Its values are then not current: it is left out of
                the inspection plan and the gauges and reported by the checks as an error

The part's tolerancing standard is ISO GPS by default (technical product documentation: ISO 1101,
ISO 5459, ISO 8015, ISO 14405, ISO 286, ISO 2768), or ASME Y14.5. They differ where it matters:

- ISO 8015 independency (ISO's default): a size tolerance controls local sizes only, never form;
  a feature that must fit needs the envelope (E) or a form tolerance. ASME's Rule #1 puts every
  size inside an envelope of perfect form at MMC, so (E) is redundant there.
- ISO 2768 general tolerances cover dimensions without an individual tolerance when the title
  block says so (e.g. ISO 2768-mK); ASME Y14.5 has none.
- ASME Y14.5 does not use I, O and Q as datum letters, and its 2018 edition dropped concentricity
  and symmetry.

Common to both: form tolerances take no datums, orientation and run-out need one, (M) and (L)
apply only to features of size, run-out is always RFS, and every datum a frame refers to must be
identified. Gauge sizes are the virtual condition (Cogorno ch. 3 and 13): a fixed gauge pin for a
hole at MMC is its MMC size minus its tolerance; a datum feature of size referenced at MMC is
simulated at its maximum material boundary.
"""

from . import gdt, iso

FORM = {"flatness", "straightness", "circularity", "cylindricity"}
ORIENTATION = {"perpendicularity", "parallelism", "angularity"}
LOCATION = {"position", "concentricity", "symmetry"}
RUNOUT = {"circular runout", "total runout"}
PROFILE = {"profile of a surface", "profile of a line"}
SIZE_FEATURES = {"hole", "pin", "width"}
NOT_DATUM_LETTERS = set("IOQ")
DIAMETER = "Ø"
ENVELOPE = "Ⓔ"
STANDARDS = ("ISO", "ASME")
FRAME_MODIFIERS = ("P", "F", "T", "CZ", "SZ", "UZ")
MODIFIER_SYMBOLS = {"P": "Ⓟ", "F": "Ⓕ", "T": "Ⓣ", "CZ": "CZ", "SZ": "SZ", "UZ": "UZ"}
TARGET_TYPES = ("point", "line", "area")
SURFACE_PARAMETERS = ("Ra", "Rz")
LAYS = ("", "=", "X", "M", "C", "R", "P")
WELD_TYPES = ("fillet", "square", "V", "bevel", "U", "J", "plug", "spot", "seam")
EDGE_CONDITIONS = ("sharp", "broken", "chamfer", "rounded", "burr-free", "undercut")


def frame_modifiers(a):
    """The frame modifiers of an fcf annotation, in canonical order, duplicates dropped."""
    return [m for m in FRAME_MODIFIERS if m in (a.get("modifiers") or [])]


def datum_translation(ref):
    """Whether a datum reference [letter, material, ...] carries datum translation."""
    return len(ref) > 2 and ref[2] == "T"


def fmt(v, digits=3):
    return f"{v:.{digits}f}"


# ------------------------------------------------------------------------ dimensions
def deviations(a, general=None):
    """(plus, minus, source) of a dimension: its fit class (ISO 286), its own tolerance, or the
    general tolerance (ISO 2768-1) the part's note gives; (0, 0, '') when none applies."""
    if a.get("basic"):
        return 0.0, 0.0, "basic"
    if a.get("fit"):
        up, lo = iso.deviations(a["fit"], a["nominal"])
        return up, -lo, f"ISO 286 {a['fit']}"           # minus as a magnitude below nominal
    p, m = a.get("plus", 0.0), a.get("minus", 0.0)
    if p or m:
        return p, m, "individual"
    g = iso.parse_general(general) if general else None
    if g and a.get("dim_type") in ("distance", "diameter", "radius", "coordinate"):
        t = iso.linear(abs(a["nominal"]), g[0])
        return t, t, f"ISO 2768-{g[0]}"
    if g and a.get("dim_type") == "angle" and a.get("shorter_side"):
        t = iso.angular(a["shorter_side"], g[0])
        return t, t, f"ISO 2768-{g[0]}"
    return 0.0, 0.0, ""


def size_limits(a, general=None):
    """(lower, upper) of a dimension."""
    p, m, _ = deviations(a, general)
    return a["nominal"] - m, a["nominal"] + p


def mmc_lmc(a, general=None):
    """(MMC, LMC) of a size dimension: a hole is at MMC when smallest, a pin when largest."""
    lo, hi = size_limits(a, general)
    if internal(a):
        return lo, hi
    return hi, lo


def internal(a):
    return a.get("feature_type") == "hole" or (a.get("feature_type") == "width" and a.get("internal", True))


def deviation_text(v, digits=3):
    """A limit deviation: signed, and a zero one as the digit 0 without a sign (ISO 129-1; ASME Y14.5 for
    metric drawings), never "-0.000" or "+0.000"."""
    if abs(v) < 0.5 * 10 ** -digits:
        return "0"
    return f"{v:+.{digits}f}"


def sheet_deviations(plus, minus, digits=3):
    """(over, under, equal) texts of a dimension's limit deviations on a drawing: both with the same number of
    decimals, the fewest that show them, at most digits (ISO 129-1); a zero one as 0; an equal pair as one
    unsigned value (after "±"). minus is a magnitude below nominal, as deviations() gives it.
    Drawings get these as text because TechDraw formats a deviation in the unit schema's unit: 0.05 mm became
    50 µm, shown as "± 50", and an H7 bore's +0.018 as "+18"."""
    tiny = 0.5 * 10 ** -digits
    decimals = 0
    for v in (plus, minus):
        if abs(v) >= tiny:
            s = f"{abs(v):.{digits}f}".rstrip("0")
            decimals = max(decimals, len(s.partition(".")[2]))
    equal = abs(plus - minus) < tiny

    def text(v):
        return "0" if abs(v) < tiny else f"{v:+.{decimals}f}"
    if equal:
        return f"{abs(plus):.{decimals}f}", f"{abs(plus):.{decimals}f}", True
    return text(plus), text(-minus), False


def dimension_text(a, digits=3):
    if a.get("dim_type") == "coordinate":
        axis = a.get("axis", "X")
        origin = f" from {a['origin']}" if a.get("origin") else ""
        body = f"{axis} {a['nominal']:+.{digits}f}{origin}" if a["nominal"] else f"{axis} 0{origin}"
        p, m = a.get("plus", 0.0), a.get("minus", 0.0)
        if a.get("basic"):
            return f"[{body}]"
        if p or m:
            body += f" ±{fmt(p, digits)}" if abs(p - m) < 1e-12 else \
                f" {deviation_text(p, digits)}/{deviation_text(-m, digits)}"
        return body
    prefix = {"diameter": DIAMETER, "radius": "R"}.get(a.get("dim_type"), "")
    count = f"{a['count']}X " if a.get("count", 1) > 1 else ""
    value = prefix + fmt(a["nominal"], digits) + ("°" if a.get("dim_type") == "angle" else "")
    env = f" {ENVELOPE}" if a.get("envelope") else ""
    if a.get("basic"):
        return f"{count}[{value}]"
    if a.get("fit"):
        up, lo = iso.deviations(a["fit"], a["nominal"])
        return f"{count}{value} {a['fit']} ({deviation_text(up, digits)}/{deviation_text(lo, digits)}){env}"
    p, m = a.get("plus", 0.0), a.get("minus", 0.0)
    if p == 0 and m == 0:
        return count + value + env
    if abs(p - m) < 1e-12:
        return f"{count}{value} ±{fmt(p, digits)}{env}"
    # signed deviations: a zone wholly above (or below) nominal reads +0.050/+0.020, never "--0.020"
    return f"{count}{value} {deviation_text(p, digits)}/{deviation_text(-m, digits)}{env}"


def lower(a):
    """The lower row of a two-row frame (dict), or None for a single frame. A lower row that is
    present with a zero or negative tolerance is still a lower row: check() reports it, rather
    than the frame silently becoming single-row everywhere."""
    low = a.get("lower")
    if a.get("kind") != "fcf" or not isinstance(low, dict) or low.get("tolerance") is None:
        return None
    return low


def composite(a):
    return lower(a) is not None and a.get("frame", "composite") == "composite"


def is_valid(a):
    return a.get("valid", True)


def text(a, digits=3):
    """The annotation as one line of text."""
    k = a["kind"]
    if k == "dimension":
        return dimension_text(a, digits)
    if k == "fcf":
        upper = (fmt(a["tolerance"], digits), a.get("diameter", False), a.get("modifier", ""),
                 [tuple(d) for d in a.get("datums", [])])
        low = lower(a)
        if low is None:
            base = gdt.callout(a["characteristic"], *upper)
        else:
            row = (fmt(low["tolerance"], digits), a.get("diameter", False), low.get("modifier", ""),
                   [tuple(d) for d in low.get("datums", [])])
            base = gdt.stacked_callout(a["characteristic"], [upper, row],
                                       a.get("frame", "composite") == "composite")
        return base + modifier_text(a, digits)
    if k == "datum":
        return f"datum feature {a['letter']}"
    if k == "datum_target":
        return datum_target_text(a, digits)
    if k == "surface_texture":
        return surface_texture_text(a)
    if k == "weld":
        return weld_text(a, digits)
    if k == "edge_condition":
        return edge_text(a, digits)
    return a.get("text", "")


def modifier_text(a, digits=3):
    """The frame modifiers as a suffix: ' Ⓟ 12.000 Ⓕ CZ' (projected height and UZ offset follow)."""
    out = []
    for m in frame_modifiers(a):
        if m == "P":
            out.append(f"Ⓟ {fmt(a.get('projected_height', 0.0), digits)}")
        elif m == "UZ":
            out.append(f"UZ {fmt(a.get('unequal_offset', 0.0), digits)}")
        else:
            out.append(MODIFIER_SYMBOLS[m])
    return (" " + " ".join(out)) if out else ""


def target_id(a):
    return f"{a.get('letter', '?')}{a.get('target', 1)}"


def datum_target_text(a, digits=3):
    kind = a.get("target_type", "point")
    if kind == "area":
        shape = a.get("target_shape", "circle")
        size = (f"Ø{fmt(a.get('size', 0.0), digits)}" if shape == "circle"
                else f"{fmt(a.get('size', 0.0), digits)}x{fmt(a.get('length', a.get('size', 0.0)), digits)}")
        what = f"area {size}"
    else:
        what = kind
    move = "movable " if a.get("movable") else ""
    loc = a.get("location")
    at = (" at (" + ", ".join(fmt(v, digits) for v in loc) + ")") if loc else ""
    return f"datum target {target_id(a)} ({move}{what}){at}"


def surface_texture_text(a):
    par = a.get("parameter", "Ra")
    val = a.get("value", 0.0)
    text = f"{par} {val:g} µm"
    if a.get("lower"):
        text += f" (min {a['lower']:g})"
    if a.get("cutoff"):
        text += f", cutoff {a['cutoff']:g} mm"
    if a.get("lay"):
        text += f", lay {a['lay']}"
    if a.get("process"):
        text += f", {a['process']}"
    return text


def weld_text(a, digits=3):
    parts = []
    if a.get("size"):
        parts.append(fmt(a["size"], digits))
    parts.append(a.get("weld_type", "fillet") + " weld")
    if a.get("length"):
        seg = f"{fmt(a['length'], digits)} long"
        if a.get("pitch"):
            seg += f" at {fmt(a['pitch'], digits)} pitch"
        parts.append(seg)
    if a.get("contour"):
        parts.append(a["contour"] + (f", {a['finish']}" if a.get("finish") else ""))
    elif a.get("finish"):
        parts.append(a["finish"])
    if a.get("other_side"):
        parts.append("both sides")
    return " ".join(parts)


def edge_text(a, digits=3):
    text = f"{a.get('edge', 'external')} edge {a.get('condition', 'broken')}"
    lo, hi = a.get("size_min", 0.0), a.get("size_max", 0.0)
    if hi:
        text += f" {fmt(lo, digits)}-{fmt(hi, digits)}" if lo and lo != hi else f" {fmt(hi, digits)}"
    return text


def _sizes(annotations):
    """{feature: its size dimension}: a diameter on a hole/pin, or the width of a slot/tab.
    Another dimension on the same feature (a distance to it, say) is not its size, and must not
    overwrite it: bonus and departure are computed from the size limits."""
    out = {}
    for a in annotations:
        if a["kind"] != "dimension" or a.get("basic") or a.get("feature_type") not in SIZE_FEATURES:
            continue
        dim = a.get("dim_type")
        if dim == "diameter" or (dim == "distance" and a.get("feature_type") == "width") or dim is None:
            out.setdefault(a.get("feature"), a)
    return out


# ------------------------------------------------------------------------ checks
def check(annotations, standard="ISO", general=None):
    """Consistency checks. Returns [(severity, id, message)], severity "error", "warning" or "note"."""
    out = []
    for a in annotations:
        if not is_valid(a):
            out.append(("error", a["id"], f"not valid, its values are not current: {a.get('invalid', 'unknown')}"))
    annotations = [a for a in annotations if is_valid(a)]
    datums = {}
    target_letters = set()
    std = standard.upper()
    g = iso.parse_general(general) if general else None
    for a in annotations:
        if a["kind"] in ("datum", "datum_target"):
            L = a.get("letter", "")
            if not L or not L.isalpha() or not L.isupper():
                out.append(("error", a["id"], f"datum letter {L!r}: use capital letters"))
            elif std == "ASME" and any(c in NOT_DATUM_LETTERS for c in L):
                out.append(("error", a["id"], f"datum letter {L}: ASME Y14.5 does not use I, O and Q"))
            if a["kind"] == "datum":
                if L in datums and datums[L]["kind"] == "datum":
                    out.append(("error", a["id"], f"datum {L} is identified twice ({datums[L]['id']} and {a['id']})"))
                elif L in target_letters:
                    out.append(("error", a["id"], f"datum {L} is defined by datum targets and by a datum "
                                "feature symbol: use one or the other"))
                datums[L] = a
            else:
                target_letters.add(L)
                datums.setdefault(L, a)
    out += _check_targets(annotations)
    for a in annotations:
        if a["kind"] in ("surface_texture", "weld", "edge_condition"):
            out += _check_annotation_kind(a)
    sizes = _sizes(annotations)
    form_on = {a.get("feature") for a in annotations if a["kind"] == "fcf" and a["characteristic"] in FORM}
    for a in annotations:
        if a["kind"] == "dimension":
            out += _check_dimension(a, std, g, general, form_on)
            continue
        if a["kind"] != "fcf":
            continue
        c, ds, mod = a["characteristic"], [d[0] for d in a.get("datums", [])], a.get("modifier", "")
        if a.get("tolerance", 0) <= 0:
            out.append(("error", a["id"], "the tolerance must be greater than zero"))
        if c in FORM and ds:
            out.append(("error", a["id"], f"{c} is a form tolerance: it takes no datum reference"))
        if (c in ORIENTATION or c in RUNOUT or c in {"concentricity", "symmetry"}) and not ds:
            out.append(("error", a["id"], f"{c} needs a datum reference"))
        if std == "ASME" and c in {"concentricity", "symmetry"}:
            out.append(("warning", a["id"], f"ASME Y14.5-2018 no longer has {c}: use position or profile"))
        if c == "position" and not ds:
            out.append(("warning", a["id"], "position without datums only locates the features to each other"))
        fos = a.get("feature_type") in SIZE_FEATURES
        if mod and not fos:
            out.append(("error", a["id"], f"{mod} applies only to a feature of size, not to a {a.get('feature_type')}"))
        if mod and c in RUNOUT | {"concentricity", "symmetry"}:
            out.append(("error", a["id"], f"{c} is always RFS; no material condition modifier"))
        if mod and c in PROFILE:
            out.append(("error", a["id"], "profile takes no material condition modifier on its tolerance"))
        if a.get("diameter") and not (fos and c in LOCATION | ORIENTATION | {"straightness"}):
            out.append(("error", a["id"], f"a Ø zone needs an axis: not for {c} on a {a.get('feature_type')}"))
        if mod and fos and a.get("feature") not in sizes:
            out.append(("warning", a["id"], "the feature has no size dimension: its MMC (and bonus) is unknown"))
        if len(set(ds)) != len(ds):
            out.append(("error", a["id"], "a datum letter is repeated in the frame"))
        low = lower(a)
        low_refs = list(low.get("datums", [])) if low else []
        if low:
            out += _check_lower(a, low, std, ds, fos)
        out += _check_modifiers(a, std, fos)
        for ref in list(a.get("datums", [])) + low_refs:
            d, dm = ref[0], (ref[1] if len(ref) > 1 else "")
            if d not in datums:
                out.append(("error", a["id"], f"datum {d} is referenced but not identified on the part"))
                continue
            if dm and d in target_letters and datums[d]["kind"] == "datum_target":
                out.append(("error", a["id"], f"datum {d} is established by datum targets: its simulators "
                            "seat on the targets, so it cannot be referenced at "
                            f"{'MMC' if dm == 'MMC' else 'LMC'} (MMB/LMB)"))
            elif dm and datums[d].get("feature_type") not in SIZE_FEATURES:
                out.append(("error", a["id"], f"datum {d} is not a feature of size: it cannot be referenced at "
                            f"{'MMC' if dm == 'MMC' else 'LMC'}"))
            if datum_translation(ref):
                if datums[d]["kind"] == "datum_target":
                    out.append(("error", a["id"], f"datum translation on {d}: a datum established by targets "
                                "has no translating simulator"))
                elif datums[d].get("feature_type") not in SIZE_FEATURES:
                    out.append(("error", a["id"], f"datum translation on {d}: only a datum feature of size "
                                "has a simulator that can translate"))
                if std == "ISO":
                    out.append(("note", a["id"], "datum translation is ASME Y14.5 notation; ISO GPS states "
                                "the datum feature simulator's constraint with ISO 5459 modifiers"))
    return out


def _check_targets(annotations):
    """Datum targets: unique ids, an area has a size, a point/line has none, targets of one letter
    share its feature (they seat on the same datum feature)."""
    out, seen, features = [], {}, {}
    for a in annotations:
        if a["kind"] != "datum_target":
            continue
        tid = target_id(a)
        if tid in seen:
            out.append(("error", a["id"], f"datum target {tid} is identified twice ({seen[tid]} and {a['id']})"))
        seen[tid] = a["id"]
        kind = a.get("target_type", "point")
        if kind not in TARGET_TYPES:
            out.append(("error", a["id"], f"datum target type {kind!r}: point, line or area"))
        if kind == "area":
            if not a.get("size") or a["size"] <= 0:
                out.append(("error", a["id"], f"area datum target {tid} needs its size "
                            "(the simulator pad's diameter or width)"))
            if a.get("target_shape", "circle") not in ("circle", "rectangle"):
                out.append(("error", a["id"], f"area datum target {tid}: shape circle or rectangle"))
            if a.get("target_shape") == "rectangle" and a.get("length") and a["length"] <= 0:
                out.append(("error", a["id"], f"area datum target {tid}: its length must be greater than zero"))
        elif a.get("size"):
            out.append(("warning", a["id"], f"{kind} datum target {tid} has a size ({a['size']:g}): "
                        "only an area target is sized; the size is ignored"))
        letter = a.get("letter", "")
        feat = a.get("feature", "")
        if letter in features and features[letter] != feat:
            out.append(("warning", a["id"], f"datum targets of {letter} sit on different features "
                        f"({features[letter]} and {feat}): targets of one datum seat on one feature"))
        features.setdefault(letter, feat)
    return out


def _check_modifiers(a, std, fos):
    """Projected zone, free state, tangent plane, CZ/SZ and unequally disposed zone: where each may
    appear (ASME Y14.5 / ISO 1101, ISO 5458 for CZ/SZ)."""
    out = []
    c = a["characteristic"]
    mods = a.get("modifiers") or []
    unknown = [m for m in mods if m not in FRAME_MODIFIERS]
    if unknown:
        out.append(("error", a["id"], f"unknown frame modifier(s) {', '.join(unknown)}: "
                    "P, F, T, CZ, SZ or UZ"))
    if "CZ" in mods and "SZ" in mods:
        out.append(("error", a["id"], "CZ (combined zone) and SZ (separate zones) contradict each other"))
    if "P" in mods:
        if c not in ("position", "perpendicularity"):
            out.append(("error", a["id"], f"a projected tolerance zone Ⓟ applies to position or "
                        f"perpendicularity of a hole or pin, not to {c}"))
        if not fos:
            out.append(("error", a["id"], "a projected tolerance zone Ⓟ needs a feature of size "
                        "(the hole or pin whose axis is projected)"))
        if not a.get("projected_height") or a["projected_height"] <= 0:
            out.append(("error", a["id"], "a projected tolerance zone Ⓟ needs its projection height"))
    if "F" in mods and c in RUNOUT | {"concentricity", "symmetry"}:
        out.append(("error", a["id"], f"free state Ⓕ does not apply to {c}: it is for a non-rigid part "
                    "restrained in its free state, checked on form, orientation, location or profile"))
    if "T" in mods and c not in FORM | ORIENTATION:
        out.append(("error", a["id"], f"a tangent plane Ⓣ applies to a form or orientation tolerance "
                    f"of a surface, not to {c}"))
    if "UZ" in mods:
        if c not in PROFILE:
            out.append(("error", a["id"], f"an unequally disposed zone (UZ) applies to profile, not to {c}"))
        off = a.get("unequal_offset")
        if off is None:
            out.append(("error", a["id"], "an unequally disposed zone needs its offset (UZ value)"))
        elif off < 0 or off > a.get("tolerance", 0):
            out.append(("error", a["id"], f"the UZ offset {off:g} lies outside the tolerance zone "
                        f"{a.get('tolerance', 0):g}: it is the displacement of the zone from the true profile"))
    if ("CZ" in mods or "SZ" in mods) and std == "ASME":
        out.append(("note", a["id"], "CZ/SZ are ISO 5458 notation; ASME Y14.5 states a pattern with "
                    "composite or single-segment frames"))
    return out


def _check_annotation_kind(a):
    """Surface texture, weld and edge condition: the values each symbol needs."""
    out, k = [], a["kind"]
    if k == "surface_texture":
        if a.get("parameter", "Ra") not in SURFACE_PARAMETERS:
            out.append(("error", a["id"], f"surface parameter {a.get('parameter')!r}: Ra or Rz"))
        if not a.get("value") or a["value"] <= 0:
            out.append(("error", a["id"], "surface texture needs its upper limit (µm)"))
        if a.get("lower") and a.get("value") and a["lower"] >= a["value"]:
            out.append(("error", a["id"], "the surface texture lower limit must be below the upper limit"))
        if a.get("lay", "") not in LAYS:
            out.append(("error", a["id"], f"lay symbol {a.get('lay')!r}: one of =, X, M, C, R, P"))
        if a.get("cutoff") and a["cutoff"] <= 0:
            out.append(("error", a["id"], "the cutoff length must be greater than zero"))
    elif k == "weld":
        if a.get("weld_type", "fillet") not in WELD_TYPES:
            out.append(("error", a["id"], f"weld type {a.get('weld_type')!r}: {', '.join(WELD_TYPES)}"))
        if a.get("weld_type", "fillet") in ("fillet", "plug", "spot") and not a.get("size"):
            out.append(("error", a["id"], f"a {a.get('weld_type', 'fillet')} weld needs its size (mm)"))
        if a.get("pitch") and not a.get("length"):
            out.append(("error", a["id"], "an intermittent weld needs its length as well as its pitch"))
        if a.get("length") and a.get("pitch") and a["pitch"] <= a["length"]:
            out.append(("error", a["id"], "the intermittent weld pitch must exceed its length"))
        if a.get("contour", "") not in ("", "flush", "convex", "concave"):
            out.append(("error", a["id"], f"weld contour {a.get('contour')!r}: flush, convex or concave"))
    else:
        if a.get("edge", "external") not in ("external", "internal"):
            out.append(("error", a["id"], "an edge condition is for an external or an internal edge"))
        if a.get("condition", "broken") not in EDGE_CONDITIONS:
            out.append(("error", a["id"], f"edge condition {a.get('condition')!r}: {', '.join(EDGE_CONDITIONS)}"))
        lo, hi = a.get("size_min", 0.0), a.get("size_max", 0.0)
        if lo < 0 or hi < 0 or (hi and lo > hi):
            out.append(("error", a["id"], "the edge size range is empty or negative"))
        if a.get("condition") in ("chamfer", "rounded") and not hi:
            out.append(("warning", a["id"], f"a {a['condition']} edge without a size range takes the "
                        "general edge condition of the title block"))
    return out


def _check_lower(a, low, std, ds, fos):
    """The lower row of a two-row frame (Cogorno ch. 12, Drake ch. 5): it refines the upper row, so it
    must be tighter; a composite lower row may only repeat the upper row's datums, in their order, and
    they orient it, never locate it."""
    out = []
    c, kind = a["characteristic"], a.get("frame", "composite")
    lds = [d[0] for d in low.get("datums", [])]
    if c not in {"position"} | PROFILE:
        out.append(("error", a["id"], f"a two-row frame is for position or profile, not {c}"))
    if low["tolerance"] <= 0:
        out.append(("error", a["id"], "the lower row's tolerance must be greater than zero"))
    elif low["tolerance"] >= a.get("tolerance", 0):
        out.append(("error", a["id"], f"the lower row ({fmt(low['tolerance'])}) must be tighter than the upper "
                    f"({fmt(a.get('tolerance', 0))}): it refines the pattern within it"))
    if kind == "composite" and lds != ds[:len(lds)]:
        out.append(("error", a["id"], f"the composite lower row may only repeat the upper row's datums in their "
                    f"order ({'|'.join(ds) or 'none'}), not {'|'.join(lds)}"))
    if len(set(lds)) != len(lds):
        out.append(("error", a["id"], "a datum letter is repeated in the lower row"))
    if low.get("modifier") and not fos:
        out.append(("error", a["id"], f"{low['modifier']} in the lower row applies only to a feature of size"))
    if low.get("modifier") and c in PROFILE:
        out.append(("error", a["id"], "profile takes no material condition modifier on its tolerance"))
    if kind == "single" and not lds:
        out.append(("warning", a["id"], "a single-segment lower row without datums is the same as a composite one: "
                    "use the composite frame"))
    if std == "ISO":
        out.append(("note", a["id"], "two-row (composite) frames are ASME Y14.5 notation; ISO GPS states a "
                    "pattern with ISO 5458 (two frames, combined zone CZ)"))
    return out


def _check_dimension(a, std, g, general, form_on):
    out = []
    if a.get("dim_type") == "coordinate":
        if a.get("axis", "X") not in ("X", "Y", "Z"):
            out.append(("error", a["id"], f"coordinate axis {a.get('axis')!r}: X, Y or Z"))
        if a.get("fit") or a.get("envelope"):
            out.append(("error", a["id"], "a coordinate dimension takes no ISO 286 class or envelope: "
                        "it locates a feature, it is not a size"))
    if a.get("dim_type") == "angle" and (a.get("fit") or a.get("envelope")):
        out.append(("error", a["id"], "an angular dimension takes no ISO 286 class or envelope"))
    if a.get("basic"):
        if a.get("plus") or a.get("minus") or a.get("fit"):
            out.append(("error", a["id"], "a theoretically exact (basic) dimension has no tolerance of its own"))
        return out
    try:
        p, m, source = deviations(a, general)
    except ValueError as e:
        return [("error", a["id"], str(e))]
    if not source:
        what = "and the part has no ISO 2768 general tolerance note" if std == "ISO" else \
            "(ASME Y14.5 has no general tolerances: give it one, or a title block tolerance)"
        out.append(("warning", a["id"], f"{dimension_text(a)} has no tolerance {what}"))
    if a.get("fit") and (a.get("plus") or a.get("minus")):
        out.append(("warning", a["id"], f"both a fit class {a['fit']} and +/- values: the fit class is used"))
    if a.get("fit"):
        _, _, kind = iso.parse_class(a["fit"])
        ft = a.get("feature_type")
        if (kind == "hole") != (ft == "hole") and ft in ("hole", "pin"):
            out.append(("error", a["id"], f"{a['fit']} is a {kind} class on a {'hole' if ft == 'hole' else 'shaft'}: "
                        f"use {'capital' if ft == 'hole' else 'lower-case'} letters"))
    fos = a.get("feature_type") in SIZE_FEATURES
    envelope = a.get("envelope") or (g is not None and g[2])
    if std == "ISO" and fos and not envelope and a.get("feature") not in form_on:
        if a.get("fit"):
            out.append(("warning", a["id"], f"{a['fit']} is a fit, but under ISO 8015 independency the size controls "
                        "only two-point sizes, not form: add the envelope (E) (ISO 14405) or a form tolerance"))
        else:
            out.append(("note", a["id"], "ISO 8015: the size limits do not control the form of this feature; "
                        "add (E) if it must mate"))
    if std == "ASME" and a.get("envelope"):
        out.append(("note", a["id"], "ASME Y14.5 Rule #1 already applies the envelope; (E) is ISO notation"))
    return out


# ------------------------------------------------------------------------ characteristics
def characteristic(a, general=None):
    """What an inspector measures and records: dimensions with a tolerance (their own, a fit
    class, or the general tolerance) and geometrical tolerances. An invalid annotation is none: its
    values are not current (the checks report it)."""
    if not is_valid(a):
        return False
    if a["kind"] == "fcf":
        return True
    if a["kind"] in ("datum_target", "surface_texture", "weld", "edge_condition"):
        return True
    if a["kind"] != "dimension" or a.get("basic"):
        return False
    try:
        return bool(deviations(a, general)[2])
    except ValueError:
        return False


def number(annotations, start=1, general=None):
    """Give every characteristic a number (its balloon), in order; others get 0."""
    n = start
    for a in annotations:
        if characteristic(a, general):
            a["number"] = n
            n += 1
        else:
            a["number"] = 0
    return annotations


def method(a):
    if a["kind"] == "datum_target":
        return ("datum simulator pad, CMM" if a.get("target_type") == "area" else
                "datum simulator, CMM")
    if a["kind"] == "surface_texture":
        return "profilometer or surface comparator"
    if a["kind"] == "weld":
        return "weld gauge and visual inspection"
    if a["kind"] == "edge_condition":
        return "edge gauge, radius gauge or visual inspection"
    if a["kind"] == "dimension":
        if a.get("envelope"):
            return "GO gauge (envelope) and two-point NO-GO, or CMM"
        return {"diameter": "bore gauge or CMM" if a.get("feature_type") == "hole" else "micrometer or CMM",
                "angle": "CMM", "radius": "radius gauge or CMM"}.get(a.get("dim_type"), "caliper, height gauge or CMM")
    if a.get("modifier") == "MMC" and a["characteristic"] in LOCATION | ORIENTATION:
        return "functional gauge (virtual condition) or CMM"
    if a["characteristic"] in FORM:
        return "surface plate and indicator, or CMM"
    if a["characteristic"] in RUNOUT:
        return "indicator on a datum axis"
    return "CMM"


def inspection_plan(annotations, digits=3, general=None):
    """One row per characteristic: number, requirement, nominal, lower and upper limit, where the
    tolerance comes from, feature, datums, method. Frames at MMC also give the tolerance at LMC."""
    annotations = [a for a in annotations if is_valid(a)]
    sizes = _sizes(annotations)
    rows = []
    for a in annotations:
        if not characteristic(a, general):
            continue
        row = {"number": a.get("number", 0), "id": a["id"], "requirement": text(a, digits), "feature": a.get("feature", ""),
               "datums": "", "method": method(a), "note": "", "tolerance_from": "individual"}
        if a["kind"] in ("datum_target", "surface_texture", "weld", "edge_condition"):
            row.update(_plan_row(a, digits))
            rows.append(row)
            continue
        if a["kind"] == "dimension":
            p, m, source = deviations(a, general)
            row.update(kind=a.get("dim_type", "distance"), nominal=a["nominal"], lower=a["nominal"] - m,
                       upper=a["nominal"] + p, tolerance_from=source)
            if source.startswith("ISO 2768"):
                row["requirement"] += f" ({source}: ±{fmt(p, digits)})"
            notes = []
            if a.get("count", 1) > 1:
                notes.append(f"{a['count']} places")
            if a.get("envelope"):
                notes.append("envelope: perfect form at MMC")
            row["note"] = "; ".join(notes)
        else:
            low = lower(a)
            segments = [(a["tolerance"], a.get("modifier", ""), a.get("datums", []), "")]
            if low:
                comp = composite(a)
                segments = [(a["tolerance"], a.get("modifier", ""), a.get("datums", []), "PLTZF" if comp else "upper"),
                            (low["tolerance"], low.get("modifier", ""), low.get("datums", []), "FRTZF" if comp else "lower")]
            size = sizes.get(a.get("feature"))
            for tol, mod, datums, seg in segments:
                r = dict(row)
                letters = "|".join(ref[0] + ({"MMC": "(M)", "LMC": "(L)"}.get(ref[1] if len(ref) > 1 else "", ""))
                                   + ("▷" if datum_translation(ref) else "") for ref in datums)
                r.update(kind=a["characteristic"], nominal=0.0, lower=0.0, upper=tol, datums=letters, segment=seg)
                notes = []
                if seg:
                    r["requirement"] = gdt.callout(a["characteristic"], fmt(tol, digits), a.get("diameter", False), mod,
                                                   [tuple(d) for d in datums])
                    notes.append(_segment_note(seg, letters))
                    r["method"] = segment_method(a, mod, seg)
                if mod in ("MMC", "LMC") and size is not None:
                    mmc, lmc = mmc_lmc(size, general)
                    at = mmc if mod == "MMC" else lmc
                    other = lmc if mod == "MMC" else mmc
                    r["upper_at_departure"] = tol + abs(other - at)
                    notes.append(f"{fmt(tol, digits)} at {mod} ({fmt(at, digits)}), up to "
                                 f"{fmt(r['upper_at_departure'], digits)} at {'LMC' if mod == 'MMC' else 'MMC'} "
                                 f"({fmt(other, digits)})")
                if not seg and frame_modifiers(a):
                    notes.append("modifiers:" + modifier_text(a, digits))
                r["note"] = "; ".join(notes)
                rows.append(r)
            continue
        rows.append(row)
    by_id = {a["id"]: a for a in annotations}
    for r in rows:
        u = by_id[r["id"]].get("uncertainty", 0.0)
        if u > 0:
            _add_uncertainty(r, u, digits)
    return rows


def _plan_row(a, digits=3):
    """Inspection plan fields of a datum target / surface texture / weld / edge condition."""
    k = a["kind"]
    if k == "datum_target":
        loc = a.get("location") or (0.0, 0.0, 0.0)
        return {"kind": "datum target", "nominal": 0.0, "lower": 0.0, "upper": 0.0,
                "datums": a.get("letter", ""), "tolerance_from": "datum target",
                "note": f"simulator seats at ({', '.join(fmt(v, digits) for v in loc)}); "
                        + ("movable: adjusts to the part" if a.get("movable") else "fixed")}
    if k == "surface_texture":
        return {"kind": a.get("parameter", "Ra"), "nominal": a.get("value", 0.0),
                "lower": a.get("lower", 0.0), "upper": a.get("value", 0.0),
                "tolerance_from": "surface texture (µm)",
                "note": "upper limit in µm" + (f", cutoff {a['cutoff']:g} mm" if a.get("cutoff") else "")}
    if k == "weld":
        size = a.get("size", 0.0)
        return {"kind": f"{a.get('weld_type', 'fillet')} weld", "nominal": size,
                "lower": size, "upper": size, "tolerance_from": "weld size (minimum)",
                "note": "size is a minimum; length/pitch as stated" if a.get("length") else "size is a minimum"}
    lo, hi = a.get("size_min", 0.0), a.get("size_max", 0.0)
    return {"kind": "edge condition", "nominal": hi, "lower": lo, "upper": hi,
            "tolerance_from": "edge condition", "note": f"{a.get('edge', 'external')} edge"}


def _add_uncertainty(r, u, digits):
    """TUR and the ISO 14253-1 acceptance limits of a plan row whose method has the uncertainty U."""
    from . import msa
    one_sided = r["kind"] not in ("distance", "diameter", "radius", "angle")
    ratio = msa.tur(r["lower"], r["upper"], u)
    acc = msa.acceptance(r["lower"], r["upper"], u, one_sided)
    r.update(uncertainty=u, tur=round(ratio, 2))
    text = f"U {fmt(u, digits)}: TUR {msa.ratio_text(ratio)} ({msa.tur_verdict(ratio)})"
    if acc is None:
        r.update(accept_lower="", accept_upper="")
        text += "; U leaves no acceptance zone (ISO 14253-1): the method cannot prove conformance"
    else:
        r.update(accept_lower=acc[0], accept_upper=acc[1])
        text += (f"; accept {fmt(acc[1], digits)} max" if one_sided else
                 f"; accept {fmt(acc[0], digits)} to {fmt(acc[1], digits)}") + " (ISO 14253-1)"
    r["note"] = "; ".join(x for x in (r["note"], text) if x)


def _segment_note(seg, letters):
    return {"PLTZF": f"pattern-locating zone: locates and orients the pattern to {letters or 'nothing'}",
            "FRTZF": "feature-relating zone: spacing of the features" + (f", orientation to {letters}" if letters else
                                                                          "; the pattern may float and turn"),
            "upper": f"upper segment: locates the pattern to {letters or 'nothing'}",
            "lower": f"lower segment: locates and orients the pattern to {letters or 'nothing'}, spacing tighter"}[seg]


def segment_method(a, mod, seg):
    """How a row of a two-row frame is verified (Cogorno ch. 13): one functional gauge per row, the
    FRTZF gauge without the location datums; or a CMM, the lower row best-fit."""
    if mod == "MMC":
        return ("functional gauge with datums" if seg in ("PLTZF", "upper") else
                "second functional gauge (orientation datums only, pins float)" if seg == "FRTZF" else
                "second functional gauge") + " or CMM"
    if seg == "FRTZF":
        return "CMM: best fit of the pattern (Analysis > Position Evaluation)"
    return "CMM"


def gauges(annotations, general=None):
    """Functional gauge elements for frames at MMC on features of size, and datum feature
    simulators at MMC (MMB). Returns rows: element, for, size, how."""
    annotations = [a for a in annotations if is_valid(a)]
    sizes = _sizes(annotations)
    datum_feature = {a["letter"]: a.get("feature") for a in annotations if a["kind"] == "datum"}
    out = []
    vc_of = {}
    for a in annotations:
        if a["kind"] != "fcf":
            continue
        size = sizes.get(a.get("feature"))
        if size is None:
            continue
        mmc, _ = mmc_lmc(size, general)
        hole = internal(size)
        count = size.get("count", 1)
        low = lower(a)
        rows = [(a["tolerance"], a.get("modifier", ""), a.get("datums", []), "")]
        if low:                       # a two-row frame takes one gauge per row (Cogorno ch. 13)
            comp = composite(a)
            rows = [(a["tolerance"], a.get("modifier", ""), a.get("datums", []), "PLTZF" if comp else "upper"),
                    (low["tolerance"], low.get("modifier", ""), low.get("datums", []), "FRTZF" if comp else "lower")]
        for tol, mod, datums, seg in rows:
            if mod != "MMC":
                continue
            vc = mmc - tol if hole else mmc + tol
            if not seg or seg in ("PLTZF", "upper") or a["characteristic"] in ORIENTATION:
                vc_of.setdefault(a.get("feature"), []).append((a, vc))
            what = text(a) if not seg else f"{seg}: " + gdt.callout(a["characteristic"], fmt(tol), a.get("diameter", False),
                                                                   mod, [tuple(d) for d in datums])
            how = f"virtual condition: MMC {mmc:g} {'-' if hole else '+'} {tol:g}"
            if seg == "FRTZF":
                letters = "|".join(d for d, _ in datums)
                how += ("; on " + letters + " only, the pins float" if letters else "; the pins float") + \
                    " (no stops for the location datums)"
            out.append({"element": ("gauge pin" if hole else "gauge hole") + (f" x{count}" if count > 1 else ""),
                        "for": what, "size": vc, "feature": a.get("feature"), "how": how})
    for letter, feat in datum_feature.items():
        # either row of a two-row frame can reference the datum at MMC (the FRTZF gauge then
        # needs the simulator even when the upper row references it RFS or not at all)
        referenced = any(a["kind"] == "fcf" and any(ref[0] == letter and len(ref) > 1 and ref[1] == "MMC"
                                                    for ref in list(a.get("datums", [])) +
                                                    list((lower(a) or {}).get("datums", [])))
                         for a in annotations)
        size = sizes.get(feat)
        if not referenced or size is None:
            continue
        hole = internal(size)
        # a secondary or tertiary datum feature at MMC is simulated at its virtual condition with respect to
        # the higher-precedence datums (its orientation tolerance); with none, at its MMC size
        cands = [vc for a, vc in vc_of.get(feat, []) if a["characteristic"] in ORIENTATION]
        cands = cands or [vc for _, vc in vc_of.get(feat, [])]
        mmc, _ = mmc_lmc(size, general)
        # The maximum material boundary is the most restrictive virtual condition: the smallest
        # boundary a datum hole's gauge pin may have (it must enter every conforming hole), the
        # largest a datum pin's gauge hole may have. (Module docstring: a datum feature of size
        # referenced at MMC is simulated at its maximum material boundary.)
        mmb = (min(cands) if hole else max(cands)) if cands else mmc
        out.append({"element": f"datum {letter} simulator ({'pin' if hole else 'hole'})", "for": f"datum {letter} at MMC",
                    "size": mmb, "feature": feat,
                    "how": "maximum material boundary: " + ("its orientation tolerance's virtual condition" if cands
                                                            else "its MMC size")})
    for a in annotations:
        if a["kind"] != "datum_target":
            continue
        kind = a.get("target_type", "point")
        element = {"point": "datum target ball", "line": "datum target blade",
                   "area": "datum target pad"}[kind]
        if a.get("movable"):
            element += " (movable)"
        loc = a.get("location")
        out.append({"element": element, "for": datum_target_text(a),
                    "size": a.get("size", 0.0) if kind == "area" else 0.0, "feature": a.get("feature", ""),
                    "how": ("seats at (" + ", ".join(f"{v:g}" for v in loc) + ")" if loc else "seats on the feature")
                           + ("; adjusts to the part" if a.get("movable") else "; fixed")})
    return out


def report(annotations, digits=3, title="PMI", standard="ISO", general=None):
    """Characteristics, gauge elements and checks as text, for the Information window."""
    number(annotations, general=general)
    std = "ISO GPS (ISO 8015 independency)" if standard.upper() == "ISO" else "ASME Y14.5 (Rule #1 envelope)"
    lines = [title, f"Standard: {std}" + (f"; general tolerances {general}" if general else ""), ""]
    plan = inspection_plan(annotations, digits, general)
    lines.append(f"{'No.':>4}  {'Requirement':<46} {'Lower':>9} {'Upper':>9}  {'Datums':<8}  Method")
    for r in plan:
        lines.append(f"{r['number']:>4}  {r['requirement'][:46]:<46} {fmt(r['lower'], digits):>9} "
                     f"{fmt(r['upper'], digits):>9}  {r['datums']:<8}  {r['method']}")
        if r["note"]:
            lines.append(f"{'':>6}{r['note']}")
    gg = gauges(annotations, general)
    if gg:
        lines += ["", "Functional gauge"]
        for e in gg:
            lines.append(f"  {e['element']:<26} {DIAMETER}{fmt(e['size'], digits):<10} {e['for']}  ({e['how']})")
    issues = check(annotations, standard, general)
    lines += ["", "Checks: " + ("no issues" if not issues else f"{len(issues)} finding(s)")]
    for sev, aid, msg in issues:
        lines.append(f"  {sev:<7} {aid}: {msg}")
    return "\n".join(lines)
