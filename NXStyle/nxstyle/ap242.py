# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP AP242 with semantic PMI (ISO 10303-242): the model and its PMI in one file that CAM, CMM
and other CAD systems read as data, not as pictures.

FreeCAD's STEP writer drops PMI. Its Windows and conda builds ship pythonocc-core, which reaches
OpenCASCADE's XCAF dimension and tolerance tools (XCAFDoc_DimTolTool) and its AP242 writer
(STEPCAFControl_Writer, GDT mode). This module maps NXStyle's PMI (pmi.py annotations) onto those:

  datum feature       -> DATUM + DATUM_FEATURE on the face
  datum references    -> DATUM_SYSTEM of DATUM_REFERENCE_COMPARTMENTs (precedence 1, 2, 3; MMB/LMB)
  diameter / radius   -> DIMENSIONAL_SIZE 'diameter' / 'radius'
  width (slot, tab)   -> DIMENSIONAL_SIZE 'thickness' on both faces (a feature of size)
  distance            -> DIMENSIONAL_LOCATION between the two faces
  deviations          -> PLUS_MINUS_TOLERANCE; an ISO 286 class adds LIMITS_AND_FITS (H, hole, 7)
  feature control     -> <characteristic>_TOLERANCE with zone form (cylindrical for Ø), material
  frame                  requirement (M)/(L) and its datum system

The mapping follows OCCT's XCAFDimTolObjects enumerations, the same ones FreeCAD's planned PMI
workbench names for its AP242 exchange (FreeCAD issue 29772, appendix A).

Written semantically where OCCT 7.8 has a slot (measured on FreeCAD 1.1.4's OCCT): angular and
coordinate (oriented) dimensions, frame modifiers free state / tangent plane / common zone /
separate requirement (GEOMETRIC_TOLERANCE_WITH_MODIFIERS), datum translation
(SIMPLE_DATUM_REFERENCE_MODIFIER .TRANSLATION.), and the label point of a dimension.
Projected tolerance zone and datum targets have AP242 entities OCCT's writer does not emit (its
datum-target setters produce a plain DATUM, and setting the target shape segfaults the writer; its
zone-modifier child writes a runout zone definition), so write() injects
PROJECTED_ZONE_DEFINITION / DATUM_TARGET into the file text, as fix_limits_and_fits already
repairs LIMITS_AND_FITS, and verifies them by reading back. The unequally disposed zone's entity
(UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE) is not injected: OCCT 7.8's reader drops the whole
tolerance when it is present (measured), so the frame is written and its UZ offset itemised.
ISO 14405 (E) envelope, basic (theoretically exact), "4X" counts and the ISO 2768 general tolerance
have no semantic slot: they are carried as a DESCRIPTIVE_REPRESENTATION_ITEM on the dimension
(OCCT's dimension description, which it does write), and a general-tolerance dimension also gets
its ISO 2768 limits as a plus-minus tolerance, so the limits survive even where the source does
not. Notes, centerlines, surface texture, weld and edge condition, saved model views and the
composite link between frame rows have no slot OCCT writes (its NotesTool/ViewTool objects produce
no entities at all, measured): they stay itemised in the export report and in pmi.json.

OCCT 7.8 writes the grade of LIMITS_AND_FITS two too high (IT7 as '9'), so its own reader returns
IT9; write() puts the IT number the annotation has into the file. The pure functions here (plan,
fix_limits_and_fits, summary) need neither FreeCAD nor OCCT.
"""

import re

from . import iso, pmi

# NXStyle characteristic -> OCCT XCAFDimTolObjects_GeomToleranceType_*
GEOM_TYPES = {
    "position": "Position",
    "flatness": "Flatness",
    "straightness": "Straightness",
    "circularity": "CircularityOrRoundness",
    "cylindricity": "Cylindricity",
    "perpendicularity": "Perpendicularity",
    "parallelism": "Parallelism",
    "angularity": "Angularity",
    "profile of a surface": "ProfileOfSurface",
    "profile of a line": "ProfileOfLine",
    "concentricity": "Concentricity",     # ISO 1101 coaxiality when the toleranced feature is an axis
    "symmetry": "Symmetry",
    "circular runout": "CircularRunout",
    "total runout": "TotalRunout",
}
# STEP entity each characteristic becomes (for summary())
ENTITY = {
    "Position": "POSITION_TOLERANCE", "Flatness": "FLATNESS_TOLERANCE",
    "Straightness": "STRAIGHTNESS_TOLERANCE", "CircularityOrRoundness": "ROUNDNESS_TOLERANCE",
    "Cylindricity": "CYLINDRICITY_TOLERANCE", "Perpendicularity": "PERPENDICULARITY_TOLERANCE",
    "Parallelism": "PARALLELISM_TOLERANCE", "Angularity": "ANGULARITY_TOLERANCE",
    "ProfileOfSurface": "SURFACE_PROFILE_TOLERANCE", "ProfileOfLine": "LINE_PROFILE_TOLERANCE",
    "Concentricity": "CONCENTRICITY_TOLERANCE", "Coaxiality": "COAXIALITY_TOLERANCE",
    "Symmetry": "SYMMETRY_TOLERANCE", "CircularRunout": "CIRCULAR_RUNOUT_TOLERANCE",
    "TotalRunout": "TOTAL_RUNOUT_TOLERANCE",
}
MATERIAL = {"MMC": "M", "LMC": "L"}
# frame modifier -> OCCT XCAFDimTolObjects_GeomToleranceModif name (child 7 of the tolerance label)
FRAME_MODIFIER_TYPES = {"F": "Free_State", "T": "Tangent_Plane", "CZ": "Common_Zone",
                        "SZ": "Separate_Requirement"}
GT_MODIFIERS = 7          # child tag of the modifiers integer array (measured: 1-based array)

# XCAF child labels of a geometric tolerance (XCAFDoc_GeomTolerance.cxx); pythonocc does not wrap
# XCAFDoc_GeomTolerance, so write() sets these attributes as XCAFDoc_GeomTolerance::SetObject does
GT_TYPE, GT_TYPE_OF_VALUE, GT_VALUE, GT_MATERIAL, GT_ZONE = 1, 2, 3, 4, 5


# ------------------------------------------------------------------ what is written (pure)
def geom_type(a, standard="ISO"):
    """OCCT type name of a feature control frame annotation."""
    t = GEOM_TYPES[a["characteristic"]]
    if t == "Concentricity" and standard == "ISO" and a.get("feature_type") in ("hole", "pin"):
        return "Coaxiality"
    return t


def dimension_type(a):
    """OCCT dimension type name, and whether the dimension is a size (one feature) or a location."""
    d = a.get("dim_type")
    if d == "diameter":
        return "Size_Diameter", True
    if d == "radius":
        return "Size_Radius", True
    if d == "angle":
        return "Location_Angular", False
    if d == "coordinate":
        # OCCT's oriented dimension segfaults its own reader (measured); a coordinate is written
        # as a linear distance to its origin face, axis/origin/sign as description text
        return "Location_LinearDistance", False
    if a.get("feature_type") == "width":
        return "Size_Thickness", True
    return "Location_LinearDistance", False


def plan(annotations, standard="ISO", general=None):
    """What write() puts into the STEP file, one record per annotation, in file order:

      {"kind": "datum", "id", "letter"}
      {"kind": "dimension", "id", "type", "size", "nominal", "upper", "lower", "fit": (letter, grade,
       "hole"/"shaft") or None, "not_written": [...]}
      {"kind": "fcf", "id", "type", "value", "diameter", "material", "datums": [(letter, precedence,
       material)], "not_written": [...]}

    upper/lower are signed deviations (mm); None when the dimension has no individual tolerance.
    """
    out = []
    for a in annotations:
        k = a["kind"]
        if k == "datum":
            out.append({"kind": "datum", "id": a["id"], "letter": a["letter"]})
        elif k == "datum_target":
            out.append({"kind": "datum_target", "id": a["id"], "letter": a["letter"],
                        "target": pmi.target_id(a), "target_type": a.get("target_type", "point"),
                        "size": a.get("size", 0.0), "movable": bool(a.get("movable")),
                        "location": a.get("location"),
                        "not_written": ["datum target size/location/movable (DATUM_TARGET carries the "
                                        "target id only; OCCT writes no target geometry)"]})
        elif k in ("surface_texture", "weld", "edge_condition"):
            out.append({"kind": k, "id": a["id"], "text": pmi.text(a),
                        "not_written": [f"{k.replace('_', ' ')} (no AP242 semantic form in OCCT)"]})
        elif k == "dimension":
            t, size = dimension_type(a)
            r = {"kind": "dimension", "id": a["id"], "type": t, "size": size, "nominal": a["nominal"],
                 "upper": None, "lower": None, "fit": None, "not_written": [], "descriptions": []}
            p, m, src = pmi.deviations(a, general)
            if src.startswith("ISO 286"):
                letter, grade, kind = iso.parse_class(a["fit"])
                r.update(upper=p, lower=-m, fit=(letter, grade, kind))
            elif src == "individual":
                r.update(upper=p, lower=-m)
            elif src.startswith("ISO 2768"):
                # the limits are written as a plus-minus tolerance and the source as a description:
                # what is lost is only that the tolerance is general, not individual
                r["general"] = (p, -m)
                r["descriptions"].append(f"{src} general tolerance")
                r["not_written"].append(f"{src} general tolerance (limits written as individual, "
                                        "source as description text)")
            if a.get("basic"):
                r["descriptions"].append("basic (theoretically exact)")
                r["not_written"].append("basic (theoretically exact)")
            if a.get("envelope"):
                r["descriptions"].append("ISO 14405 envelope (E)")
                r["not_written"].append("ISO 14405 envelope (E)")
            if a.get("count", 1) > 1:
                r["descriptions"].append(f"{a['count']}X")
                r["not_written"].append(f"{a['count']}X")
            if a.get("dim_type") == "coordinate":
                r["axis"] = a.get("axis", "X")
                r["coordinate"] = True
                r["descriptions"].append(f"coordinate {r['axis']} {a['nominal']:+g}"
                                         + (f" from {a['origin']}" if a.get("origin") else ""))
                r["not_written"].append("coordinate axis/origin/sign (written as a linear distance "
                                        "to the origin face, axis and sign as description text)")
            out.append(r)
        elif k == "fcf":
            mods = pmi.frame_modifiers(a)
            r = {"kind": "fcf", "id": a["id"], "type": geom_type(a, standard), "value": a["tolerance"],
                 "diameter": bool(a.get("diameter")), "material": MATERIAL.get(a.get("modifier", ""), ""),
                 "datums": [(d[0], i, MATERIAL.get(d[1] if len(d) > 1 else "", ""))
                            for i, d in enumerate(a.get("datums", []), 1)],
                 "translation": [d[0] for d in a.get("datums", []) if pmi.datum_translation(d)],
                 "modifiers": [m for m in mods if m in FRAME_MODIFIER_TYPES],
                 "projected_height": a.get("projected_height", 0.0) if "P" in mods else 0.0,
                 "unequal_offset": a.get("unequal_offset") if "UZ" in mods else None,
                 # UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE is valid AP242, but OCCT 7.8's reader
                 # drops the whole tolerance when it is present (measured), so it is not injected:
                 # the frame is written, its UZ offset is the loss
                 "not_written": [f"unequally disposed zone offset {a.get('unequal_offset'):g} "
                                 "(OCCT's reader drops a tolerance carrying it)"] if "UZ" in mods else []}
            low = pmi.lower(a)
            if low:
                # the lower row goes out as a second tolerance on the same faces; OCCT's XCAF has no relationship
                # that ties it to the upper one, so a composite frame reads back as two single-segment frames
                r["lower"] = {"value": low["tolerance"], "material": MATERIAL.get(low.get("modifier", ""), ""),
                              "datums": [(d[0], i, MATERIAL.get(d[1] if len(d) > 1 else "", ""))
                                         for i, d in enumerate(low.get("datums", []), 1)],
                              "translation": [d[0] for d in low.get("datums", [])
                                              if pmi.datum_translation(d)]}
                if pmi.composite(a):
                    r["not_written"].append("the composite link between the rows (written as two frames)")
            out.append(r)
    return out


# ------------------------------------------------------------------ the file (pure)
_LAF = re.compile(r"LIMITS_AND_FITS\s*\(\s*'((?:[^']|'')*)'\s*,\s*'((?:[^']|'')*)'\s*,"
                  r"\s*'((?:[^']|'')*)'\s*,\s*'((?:[^']|'')*)'\s*\)")


def _laf_spans(text):
    """[(start, end, (letter, kind, grade, rest))] of LIMITS_AND_FITS entities in STEP text,
    ignoring any inside strings or comments and allowing Part 21 spacing and '' escapes."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text[i] == "'":
            i += 1
            while i < n:
                if text[i] == "'":
                    if text[i + 1:i + 2] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        m = _LAF.match(text, i)
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            out.append((m.start(), m.end(), tuple(g.replace("''", "'") for g in m.groups())))
            i = m.end()
            continue
        i += 1
    return out


def _parse(text):
    """The p21.File of a STEP text, or None when it is a fragment the Part 21 reader refuses
    (the regex fallbacks below then do their best, as before)."""
    from . import p21
    try:
        return p21.loads(text)
    except Exception:
        return None


def _measure_value(v):
    """The number of a measure parameter: a plain number, a Typed measure, or None."""
    from . import p21
    if isinstance(v, p21.Typed):
        return _measure_value(v.value)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not isinstance(v, p21.Ref):
        return float(v)
    return None


def _instance_measure(inst):
    """The number an instance carries as a measure (MEASURE_WITH_UNIT and friends), or None."""
    from . import p21
    if inst is None:
        return None
    for r in inst.records:
        for p in r.params:
            v = _measure_value(p)
            if v is not None:
                return v
            if isinstance(p, p21.Typed):
                v = _measure_value(p.value)
                if v is not None:
                    return v
    return None


def _nominal_of_dimension(f, dim_ref):
    """Nominal of a DIMENSIONAL_SIZE/LOCATION instance, through its
    DIMENSIONAL_CHARACTERISTIC_REPRESENTATION to the representation's measure item."""
    from . import p21
    for inst in f:
        r = inst.record("DIMENSIONAL_CHARACTERISTIC_REPRESENTATION")
        if r is None or len(r.params) < 2 or not isinstance(r.params[0], p21.Ref) \
                or int(r.params[0]) != int(dim_ref) or not isinstance(r.params[1], p21.Ref):
            continue
        rep = f.get(r.params[1])
        if rep is None:
            continue
        for rec in rep.records:
            for p in rec.params:
                if isinstance(p, list):
                    for item in p:
                        if isinstance(item, p21.Ref):
                            v = _instance_measure(f.get(item))
                            if v is not None:
                                return v
    return None


def fix_limits_and_fits(text, fits):
    """Put the ISO 286 class each dimension has into the LIMITS_AND_FITS entities of a STEP file.

    fits: (letter, grade, 'hole'/'shaft') per dimension with a class, optionally with its
    nominal as a fourth element. OCCT writes the letter and kind of each entity correctly and
    only the grade two too high (see the module docstring), so an entity is matched to its
    dimension by letter and kind -- and by nominal, through the entity graph
    (PLUS_MINUS_TOLERANCE -> dimensional characteristic -> nominal), when nominals are given
    or the letter/kind alone is ambiguous -- never by file order, which would swap classes
    between dimensions when OCCT emits them in another order. Returns (text, entities changed);
    the text is unchanged when the counts disagree or a match is ambiguous."""
    spans = _laf_spans(text)
    fits = [tuple(x) for x in fits]
    if len(spans) != len(fits):
        return text, 0
    # nominal of each entity, when the text parses and the graph carries it
    nominals = [None] * len(spans)
    f = _parse(text)
    if f is not None:
        from . import p21
        laf_ids = [inst.id for inst in f if inst.record("LIMITS_AND_FITS") is not None]
        if len(laf_ids) == len(spans):
            for k, iid in enumerate(laf_ids):
                for inst in f:
                    r = inst.record("PLUS_MINUS_TOLERANCE")
                    if r is not None and len(r.params) >= 2 and isinstance(r.params[0], p21.Ref) \
                            and int(r.params[0]) == iid and isinstance(r.params[1], p21.Ref):
                        nominals[k] = _nominal_of_dimension(f, r.params[1])
                        break
    remaining = list(range(len(fits)))
    assignment = []
    for k, (_s, _e, (letter, kind, _grade, _rest)) in enumerate(spans):
        cands = [j for j in remaining
                 if fits[j][0].upper() == letter.upper() and fits[j][2].lower() == kind.lower()]
        if nominals[k] is not None:
            by_nominal = [j for j in cands if len(fits[j]) > 3 and fits[j][3] is not None
                          and abs(float(fits[j][3]) - nominals[k]) < 1e-9]
            if by_nominal:
                cands = by_nominal
        if len(cands) != 1:
            # identical classes are interchangeable; anything else is ambiguous: decline
            if cands and len({(fits[j][0], fits[j][1], fits[j][2]) for j in cands}) == 1:
                cands = cands[:1]
            else:
                return text, 0
        assignment.append(cands[0])
        remaining.remove(cands[0])
    out, pos, changed = [], 0, 0
    for (start, end, (_letter, _kind, _grade, rest)), j in zip(spans, assignment):
        letter, grade, kind = fits[j][0], fits[j][1], fits[j][2]
        new = f"LIMITS_AND_FITS('{letter}','{kind}','{grade}','{rest.replace(chr(39), chr(39) * 2)}')"
        out.append(text[pos:start])
        out.append(new)
        changed += new != text[start:end]
        pos = end
    out.append(text[pos:])
    return "".join(out), changed


def _entities(text):
    """{id: 'ENTITY(...)'} of a STEP file's DATA section, complex entities joined to one line.
    Regex fallback for fragments; whole files are read with the Part 21 parser."""
    body = text[text.find("DATA;"):]
    out = {}
    for m in re.finditer(r"#(\d+)\s*=\s*(.*?);\s*(?=#\d+\s*=|ENDSEC)", body, re.S):
        out[int(m.group(1))] = " ".join(m.group(2).split())
    return out


_NUM = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:E[-+]?\d+)?)"


def signed_tolerances(text):
    """[(nominal, lower, upper)] of every ± tolerance in a STEP file, signed as written (OCCT's reader
    returns only the size of the lower bound, so a lower bound above nominal would come back below it)."""
    f = _parse(text)
    if f is not None:
        from . import p21
        out = []
        for inst in f:
            r = inst.record("PLUS_MINUS_TOLERANCE")
            if r is None or len(r.params) < 2 or not all(isinstance(p, p21.Ref) for p in r.params[:2]):
                continue
            tv_inst = f.get(r.params[0])
            tv = tv_inst.record("TOLERANCE_VALUE") if tv_inst is not None else None
            nominal = _nominal_of_dimension(f, r.params[1])
            if tv is None or nominal is None or len(tv.params) < 2:
                continue
            lo = _instance_measure(f.get(tv.params[0])) if isinstance(tv.params[0], p21.Ref) else None
            up = _instance_measure(f.get(tv.params[1])) if isinstance(tv.params[1], p21.Ref) else None
            if lo is not None and up is not None:
                out.append((nominal, lo, up))
        return out
    ents = _entities(text)

    def number(i):
        e = ents.get(i, "")
        m = re.search(r"MEASURE\(" + _NUM + r"\)", e) or re.search(r"MEASURE_WITH_UNIT\(" + _NUM, e)
        return float(m.group(1)) if m else None

    nominal = {}
    for e in ents.values():
        m = re.match(r"DIMENSIONAL_CHARACTERISTIC_REPRESENTATION\(#(\d+),#(\d+)\)", e)
        if m:
            rep = ents.get(int(m.group(2)), "")
            items = re.findall(r"#(\d+)", rep)
            vals = [number(int(i)) for i in items]
            vals = [v for v in vals if v is not None]
            if vals:
                nominal[int(m.group(1))] = vals[0]
    out = []
    for e in ents.values():
        m = re.match(r"PLUS_MINUS_TOLERANCE\(#(\d+),#(\d+)\)", e)
        if not m:
            continue
        tv = re.match(r"TOLERANCE_VALUE\(#(\d+),#(\d+)\)", ents.get(int(m.group(1)), ""))
        if tv and int(m.group(2)) in nominal:
            lo, up = number(int(tv.group(1))), number(int(tv.group(2)))
            if lo is not None and up is not None:
                out.append((nominal[int(m.group(2))], lo, up))
    return out


def summary(text):
    """The semantic PMI a STEP file holds, read from its entities:
    {"schema", "datums": [letters], "datum_systems": n, "dimensions": {"diameter": n, ...},
     "locations": n, "plus_minus": n, "fits": ["H7", ...], "tolerances": {"POSITION_TOLERANCE": n},
     "material_requirements": n, "values": [tolerance values]}

    Read with the Part 21 parser, so semicolons or escaped apostrophes inside strings, named
    DATA sections and several DATA sections are all handled; the regex reading below is only
    a fallback for fragments that are not whole exchange structures."""
    f = _parse(text)
    if f is not None:
        return _summary_parsed(f)
    head = text[: text.find("DATA;")] if "DATA;" in text else text[:4000]
    sm = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^'{]*)", head)
    ents = _entities(text)
    s = {"schema": sm.group(1).strip(" .") if sm else "", "datums": [], "datum_systems": 0, "dimensions": {},
         "locations": 0, "plus_minus": 0, "fits": [], "tolerances": {}, "material_requirements": 0, "values": [],
         "descriptions": [], "datum_targets": [], "modifiers": [], "projected_zones": 0, "unequal_zones": 0}
    measures = {}
    for i, e in ents.items():
        m = re.match(r"LENGTH_MEASURE_WITH_UNIT\(LENGTH_MEASURE\(([-+0-9.E]+)\)", e)
        if m:
            measures[i] = float(m.group(1))
    types = set(ENTITY.values())
    toleranced = set()
    for i, e in ents.items():
        if e.startswith("DATUM("):
            s["datums"].append(e.split("'")[-2])
        elif e.startswith("DATUM_SYSTEM("):
            s["datum_systems"] += 1
        elif e.startswith("DIMENSIONAL_SIZE("):
            kind = e.split("'")[-2]
            s["dimensions"][kind] = s["dimensions"].get(kind, 0) + 1
        elif e.startswith(("DIMENSIONAL_LOCATION(", "DIRECTED_DIMENSIONAL_LOCATION(", "ANGULAR_LOCATION(")):
            s["locations"] += 1
        elif e.startswith("PLUS_MINUS_TOLERANCE("):          # a class adds a second one to the same dimension
            toleranced.add(e.rstrip(")").split(",")[-1].strip())
        m = _LAF.search(e)
        if m:
            s["fits"].append(f"{m.group(1)}{m.group(3)}")
        if "TOLERANCE" in e:
            found = [t for t in types if re.search(rf"\b{t}\(", e)]
            for t in found:
                s["tolerances"][t] = s["tolerances"].get(t, 0) + 1
            if found:
                if "MAXIMUM_MATERIAL_REQUIREMENT" in e or "LEAST_MATERIAL_REQUIREMENT" in e:
                    s["material_requirements"] += 1
                ref = re.search(r"GEOMETRIC_TOLERANCE\('[^']*','[^']*',#(\d+)", e) or \
                    re.match(r"\w+\('[^']*','[^']*',#(\d+)", e)
                if ref and int(ref.group(1)) in measures:
                    s["values"].append(measures[int(ref.group(1))])
    s["plus_minus"] = len(toleranced)
    s["datums"].sort()
    s["fits"].sort()
    s["values"].sort()
    return s


def _summary_parsed(f):
    from . import p21
    schemas = f.schemas
    schema = schemas[0].split("{")[0].strip(" .") if schemas else ""
    s = {"schema": schema, "datums": [], "datum_systems": 0, "dimensions": {},
         "locations": 0, "plus_minus": 0, "fits": [], "tolerances": {}, "material_requirements": 0, "values": [],
         "descriptions": [], "datum_targets": [], "modifiers": [], "projected_zones": 0, "unequal_zones": 0}
    types = set(ENTITY.values())
    toleranced = set()
    for inst in f:
        names = inst.names
        for r in inst.records:
            if r.name == "DATUM" and r.params and isinstance(r.params[-1], str):
                s["datums"].append(r.params[-1])
            elif r.name == "DATUM_SYSTEM":
                s["datum_systems"] += 1
            elif r.name == "DIMENSIONAL_SIZE" and len(r.params) >= 2 and isinstance(r.params[1], str):
                s["dimensions"][r.params[1]] = s["dimensions"].get(r.params[1], 0) + 1
            elif r.name in ("DIMENSIONAL_LOCATION", "DIRECTED_DIMENSIONAL_LOCATION", "ANGULAR_LOCATION"):
                s["locations"] += 1
            elif r.name == "PLUS_MINUS_TOLERANCE" and len(r.params) >= 2:
                toleranced.add(int(r.params[1]) if isinstance(r.params[1], p21.Ref) else repr(r.params[1]))
            elif r.name == "LIMITS_AND_FITS" and len(r.params) >= 3:
                s["fits"].append(f"{r.params[0]}{r.params[2]}")
            elif r.name == "DESCRIPTIVE_REPRESENTATION_ITEM" and len(r.params) >= 2:
                s["descriptions"].append(str(r.params[1]))
            elif r.name == "DATUM_TARGET" and r.params:
                s["datum_targets"].append(str(r.params[0]))
            elif r.name == "PROJECTED_ZONE_DEFINITION":
                s["projected_zones"] += 1
            elif r.name == "UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE":
                s["unequal_zones"] += 1
            elif r.name == "GEOMETRIC_TOLERANCE_WITH_MODIFIERS":
                for p_ in r.params:
                    for x in (p_ if isinstance(p_, list) else [p_]):
                        if isinstance(x, p21.Enum):
                            s["modifiers"].append(str(x))
        found = [t for t in types if t in names]
        for t in found:
            s["tolerances"][t] = s["tolerances"].get(t, 0) + 1
        if found:
            mods = inst.record("GEOMETRIC_TOLERANCE_WITH_MODIFIERS")
            if mods is not None and any(isinstance(x, p21.Enum) and str(x) in
                                        ("MAXIMUM_MATERIAL_REQUIREMENT", "LEAST_MATERIAL_REQUIREMENT")
                                        for p in mods.params for x in (p if isinstance(p, list) else [p])):
                s["material_requirements"] += 1
            # the tolerance value: the measure the GEOMETRIC_TOLERANCE (or the tolerance record
            # itself, in the simple form) points at
            for r in inst.records:
                if r.name == "GEOMETRIC_TOLERANCE" or r.name in types:
                    for p in r.params:
                        if isinstance(p, p21.Ref):
                            v = _instance_measure(f.get(p))
                            if v is not None:
                                s["values"].append(v)
                                break
                    else:
                        continue
                    break
    s["plus_minus"] = len(toleranced)
    s["datums"].sort()
    s["fits"].sort()
    s["values"].sort()
    return s

def summary_text(s):
    dims = ", ".join(f"{n} {k}" for k, n in sorted(s["dimensions"].items())) or "none"
    tols = ", ".join(f"{n} {k.replace('_TOLERANCE', '').lower().replace('_', ' ')}"
                     for k, n in sorted(s["tolerances"].items())) or "none"
    return (f"schema {s['schema']}; datums {', '.join(s['datums']) or 'none'} ({s['datum_systems']} datum systems); "
            f"sizes: {dims}; locations: {s['locations']}; with ± tolerances: {s['plus_minus']}; "
            f"fits: {', '.join(s['fits']) or 'none'}; geometric tolerances: {tols}")


# ------------------------------------------------------------------ entities OCCT does not emit (pure)
def _length_measure(f, value):
    """A LENGTH_MEASURE_WITH_UNIT instance for value, reusing the file's length unit."""
    from . import p21
    unit = None
    for inst in f:
        r = inst.record("LENGTH_MEASURE_WITH_UNIT")
        if r is not None and len(r.params) >= 2 and isinstance(r.params[1], p21.Ref):
            unit = r.params[1]
            break
    if unit is None:
        return None
    return f.add("LENGTH_MEASURE_WITH_UNIT", p21.Typed("LENGTH_MEASURE", float(value)), unit)


def inject_projected_zones(text, heights):
    """Replace the runout zone definitions OCCT writes for a projected zone (child 5/6 of the
    tolerance label) with PROJECTED_ZONE_DEFINITION(zone, projection length), one per height.
    Returns (text, injected); the text is unchanged when the counts disagree."""
    f = _parse(text)
    if f is None or not heights:
        return text, 0
    defs = [i for i in f if i.record("RUNOUT_ZONE_DEFINITION") is not None]
    if len(defs) != len(heights):
        return text, 0
    # match by the orientation angle OCCT wrote from the projection height
    remaining = list(heights)
    for inst in defs:
        r = inst.record("RUNOUT_ZONE_DEFINITION")
        zone = r.params[0]
        angle = None
        for other in f:
            o = other.record("RUNOUT_ZONE_ORIENTATION")
            if o is not None and o.params and isinstance(o.params[0], type(zone)):
                angle = _instance_measure(f.get(o.params[0]))
        match = next((h for h in remaining if angle is not None and abs(h - angle) < 1e-9), None)
        if match is None:
            return text, 0
        remaining.remove(match)
        measure = _length_measure(f, match)
        if measure is None:
            return text, 0
        inst.records = [type(r)("PROJECTED_ZONE_DEFINITION", [zone, measure])]
        for other in list(f):       # the runout orientation OCCT wrote for the height is now orphaned
            o = other.record("RUNOUT_ZONE_ORIENTATION")
            if o is not None and o.params and isinstance(o.params[0], type(zone)):
                for section in f.sections:
                    section.instances.pop(other.id, None)
                    if isinstance(o.params[0], type(zone)):
                        section.instances.pop(int(o.params[0]), None)
    from . import p21
    return p21.dumps(f), len(heights)


def inject_unequal_zones(text, offsets):
    """Add UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE(displacement) to profile tolerance instances,
    one per (entity name, tolerance value, offset). Returns (text, injected)."""
    from . import p21
    f = _parse(text)
    if f is None or not offsets:
        return text, 0
    done = 0
    for entity, value, offset in offsets:
        cands = []
        for inst in f:
            if entity not in inst.names or "UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE" in inst.names:
                continue
            for r in inst.records:
                if r.name == "GEOMETRIC_TOLERANCE":
                    for p_ in r.params:
                        if isinstance(p_, p21.Ref) and abs((_instance_measure(f.get(p_)) or -1) - value) < 1e-12:
                            cands.append(inst)
        if len(cands) != 1:
            return text, 0
        measure = _length_measure(f, offset)
        if measure is None:
            return text, 0
        cands[0].records.append(p21.Record("UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE", [measure]))
        cands[0].records.sort(key=lambda r: r.name)
        done += 1
    return p21.dumps(f), done


def inject_datum_targets(text, targets):
    """Add a DATUM_TARGET complex instance per (letter, target id), cloned from the datum feature
    of that letter (its shape aspect and geometric usage), related to the same DATUM.
    Returns (text, injected)."""
    from . import p21
    f = _parse(text)
    if f is None or not targets:
        return text, 0
    done = 0
    for letter, tid in targets:
        datum = next((i for i in f if (r := i.record("DATUM")) is not None and r.params
                      and r.params[-1] == letter), None)
        if datum is None:
            return text, 0
        feature = None
        for inst in f:
            r = inst.record("SHAPE_ASPECT_RELATIONSHIP")
            if r is not None and len(r.params) >= 4 and isinstance(r.params[3], p21.Ref) \
                    and int(r.params[3]) == datum.id and isinstance(r.params[2], p21.Ref):
                cand = f.get(r.params[2])
                if cand is not None and cand.record("DATUM_FEATURE") is not None \
                        and "DATUM_TARGET" not in cand.names:
                    feature = cand
                    break
        if feature is None:
            return text, 0
        params = list(feature.record("DATUM_FEATURE").params)
        target_ref = f.add_complex([("DATUM_FEATURE", params), ("DATUM_TARGET", [tid])])
        for inst in list(f):
            r = inst.record("GEOMETRIC_ITEM_SPECIFIC_USAGE")
            if r is not None and len(r.params) >= 3 and isinstance(r.params[1], p21.Ref) \
                    and int(r.params[1]) == feature.id:
                f.add("GEOMETRIC_ITEM_SPECIFIC_USAGE", r.params[0], target_ref, r.params[2])
                break
        f.add("SHAPE_ASPECT_RELATIONSHIP", "", None, target_ref, p21.Ref(datum.id))
        done += 1
    return p21.dumps(f), done


MODIFIER_ENUMS = {"FREE_STATE": "F", "TANGENT_PLANE": "T", "COMMON_ZONE": "CZ",
                  "SEPARATE_REQUIREMENT": "SZ"}


def file_modifiers(text):
    """[(tolerance entity, value, [modifier codes], projected height or 0, UZ offset or None)] from
    a STEP file's entities: OCCT's reader does not surface frame modifiers, projected zones or UZ
    offsets in its XCAF labels (measured), so import reads them from the file itself."""
    from . import p21
    f = _parse(text)
    if f is None:
        return []
    projected = {}
    for inst in f:
        r = inst.record("PROJECTED_ZONE_DEFINITION")
        if r is not None and len(r.params) >= 2:
            zone = f.get(r.params[0]) if isinstance(r.params[0], p21.Ref) else None
            zr = zone.record("TOLERANCE_ZONE") if zone is not None else None
            height = _instance_measure(f.get(r.params[1])) if isinstance(r.params[1], p21.Ref) else None
            if zr is not None and len(zr.params) >= 5 and isinstance(zr.params[4], list):
                for ref in zr.params[4]:
                    if isinstance(ref, p21.Ref):
                        projected[int(ref)] = height
    out = []
    for inst in f:
        entity = next((n for n in inst.names if n in set(ENTITY.values())), None)
        if entity is None:
            continue
        value = None
        for r in inst.records:
            if r.name == "GEOMETRIC_TOLERANCE":
                for p_ in r.params:
                    if isinstance(p_, p21.Ref) and value is None:
                        value = _instance_measure(f.get(p_))
        mods = []
        r = inst.record("GEOMETRIC_TOLERANCE_WITH_MODIFIERS")
        if r is not None:
            for p_ in r.params:
                for x in (p_ if isinstance(p_, list) else [p_]):
                    if isinstance(x, p21.Enum) and str(x) in MODIFIER_ENUMS:
                        mods.append(MODIFIER_ENUMS[str(x)])
        unequal = None
        r = inst.record("UNEQUALLY_DISPOSED_GEOMETRIC_TOLERANCE")
        if r is not None and r.params and isinstance(r.params[0], p21.Ref):
            unequal = _instance_measure(f.get(r.params[0]))
        out.append((entity, value, mods, projected.get(inst.id, 0.0) or 0.0, unequal))
    return out


# ------------------------------------------------------------------ writing (FreeCAD + OCCT)
def available():
    """True when this FreeCAD has pythonocc with the XCAF tolerance tools and the AP242 writer."""
    try:
        import OCC.Core.XCAFDimTolObjects  # noqa: F401
        from OCC.Core.STEPCAFControl import STEPCAFControl_Writer  # noqa: F401
        return True
    except Exception:
        return False


def _match(shape, sub, tol=1e-6):
    """1-based index of the face (or edge) of shape that is sub, by identity or by geometry."""
    items = shape.Faces if sub.ShapeType == "Face" else shape.Edges
    for i, f in enumerate(items, 1):
        if f.isSame(sub):
            return i
    size = max(shape.BoundBox.DiagonalLength, 1.0)
    measure = (lambda s: s.Area) if sub.ShapeType == "Face" else (lambda s: s.Length)
    m0, c0 = measure(sub), sub.CenterOfMass
    for i, f in enumerate(items, 1):
        if abs(measure(f) - m0) <= tol * max(m0, 1.0) and (f.CenterOfMass - c0).Length <= tol * size and \
                type(getattr(f, "Surface", getattr(f, "Curve", None))) is \
                type(getattr(sub, "Surface", getattr(sub, "Curve", None))):
            return i
    return None


def write(objs, pmi_objs, path, standard="ISO", general=None, names=None, colors=None):
    """STEP AP242 of the solids objs with the semantic PMI of pmi_objs (pmi_ui PMIFeature objects).

    Returns (summary of the written file, problems): a problem is an annotation that could not be
    attached (its face is on none of objs) or an attribute OCCT cannot carry."""
    import Part

    from OCC.Core.IFSelect import IFSelect_RetDone
    from OCC.Core.Interface import Interface_Static
    from OCC.Core.Quantity import Quantity_Color, Quantity_TOC_RGB
    from OCC.Core.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Writer
    from OCC.Core.TCollection import TCollection_HAsciiString
    from OCC.Core.TDataStd import TDataStd_Integer, TDataStd_IntegerArray, TDataStd_Name, TDataStd_Real
    from OCC.Core.TDF import TDF_Label, TDF_LabelSequence
    from OCC.Core.TDocStd import TDocStd_Document
    from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCC.Core.TopExp import topexp
    from OCC.Core.TopTools import TopTools_IndexedMapOfShape
    from OCC.Core.XCAFDoc import XCAFDoc_ColorSurf, XCAFDoc_Datum, XCAFDoc_Dimension, XCAFDoc_DocumentTool
    import OCC.Core.XCAFDimTolObjects as X

    from . import claims, pmi_ui, refs

    STEPCAFControl_Controller.Init()
    Interface_Static.SetCVal("write.step.schema", "AP242DIS")
    Interface_Static.SetCVal("write.step.unit", "MM")

    doc = TDocStd_Document("pythonocc-xcaf")
    shapes = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
    dimtol = XCAFDoc_DocumentTool.DimTolTool(doc.Main())
    colortool = XCAFDoc_DocumentTool.ColorTool(doc.Main())

    parts = []                       # (FreeCAD global shape, XCAF label, face map, edge map)
    for o in objs:
        g = claims.global_shape(o)          # where refs.resolve puts the PMI faces, inside assemblies too
        label = shapes.AddShape(Part.__toPythonOCC__(g), False, False)
        name = str((names or {}).get(o.Name, o.Label))
        TDataStd_Name.Set(label, name)
        if shapes.IsReference(label):        # a located shape: sub-shapes hang on the shape it refers to
            simple = TDF_Label()
            if shapes.GetReferredShape(label, simple) and not simple.IsNull():
                label = simple
                TDataStd_Name.Set(label, name)
        rgb = (colors or {}).get(o.Name)
        if rgb:
            colortool.SetColor(label, Quantity_Color(*rgb[:3], Quantity_TOC_RGB), XCAFDoc_ColorSurf)
        fmap, emap = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
        topexp.MapShapes(shapes.GetShape(label), TopAbs_FACE, fmap)
        topexp.MapShapes(shapes.GetShape(label), TopAbs_EDGE, emap)
        parts.append((g, label, fmap, emap))

    problems = []

    def labels_of(p):
        """XCAF sub-shape labels of the faces/edges a PMI object is attached to."""
        out = []
        for o, subs in p.References:
            for s in subs or [""]:
                try:
                    sub = refs.resolve(o, s)
                except Exception as e:
                    problems.append(f"{p.Label}: {refs.describe(o, s)}: {e}")
                    continue
                for g, root, fmap, emap in parts:
                    i = _match(g, sub)
                    if i is None:
                        continue
                    occ = (fmap if sub.ShapeType == "Face" else emap).FindKey(i)
                    lab = TDF_Label()
                    if not shapes.FindSubShape(root, occ, lab):
                        lab = shapes.AddSubShape(root, occ)
                    if lab.IsNull():
                        problems.append(f"{p.Label}: {refs.describe(o, s)} could not be labelled in STEP")
                    else:
                        out.append(lab)
                    break
                else:
                    problems.append(f"{p.Label}: {refs.describe(o, s)} is not on an exported solid")
        return out

    def seq(labels):
        q = TDF_LabelSequence()
        for lab in labels:
            q.Append(lab)
        return q

    objs_by_id = {p.Name: p for p in pmi_objs}
    anns = []
    for p in pmi_objs:
        a = pmi_ui.semantic(p)
        if a["kind"] not in ("datum", "datum_target", "dimension", "fcf",
                             "surface_texture", "weld", "edge_condition"):
            # a note or a centerline: no semantic AP242 form OCCT writes (measured: its NotesTool
            # objects produce no entities), so it stays in pmi.json and is itemised here
            problems.append(f"{p.Label}: a {a['kind']} has no AP242 semantic form in OCCT; not written")
        elif pmi.is_valid(a):
            anns.append(a)
        else:                                  # its values are not current: not written as if they were
            problems.append(f"{p.Label}: not valid ({a.get('invalid', '')}); not written")
    datum_faces = {}
    for a in anns:
        if a["kind"] in ("datum", "datum_target"):
            faces = labels_of(objs_by_id[a["id"]])
            known = datum_faces.setdefault(a["letter"], [])
            for lab in faces:
                if all(lab != k for k in known):
                    known.append(lab)

    def datum(letter, position, material="", translation=False):
        faces = datum_faces.get(letter)
        if not faces:
            problems.append(f"datum {letter} is referenced but has no datum feature symbol or datum target")
            return None
        lab = dimtol.AddDatum()
        d = X.XCAFDimTolObjects_DatumObject()
        d.SetName(TCollection_HAsciiString(letter))
        d.SetPosition(position)
        if material:
            d.AddModifier(X.XCAFDimTolObjects_DatumSingleModif_MaximumMaterialRequirement if material == "M"
                          else X.XCAFDimTolObjects_DatumSingleModif_LeastMaterialRequirement)
        if translation:
            d.AddModifier(X.XCAFDimTolObjects_DatumSingleModif_Translation)
        XCAFDoc_Datum.Set(lab).SetObject(d)
        dimtol.SetDatum(seq(faces), lab)
        return lab

    fits, projected, targets = [], [], []
    referenced = {d[0] for a in anns if a["kind"] == "fcf"
                  for d in list(a.get("datums", [])) + list((pmi.lower(a) or {}).get("datums", []))}
    written_datums = set()
    for a, r in zip(anns, plan(anns, standard, general)):
        p = objs_by_id[a["id"]]
        for what in r.get("not_written", []):
            carried = bool(r.get("descriptions")) and r["kind"] == "dimension"
            problems.append(f"{p.Label}: {what} has no semantic AP242 form in OCCT"
                            + ("; carried as description text on the dimension" if carried else "; not written"))
        if r["kind"] in ("surface_texture", "weld", "edge_condition"):
            continue
        if r["kind"] in ("datum", "datum_target"):
            if r["kind"] == "datum_target":
                targets.append((r["letter"], r["target"]))
            if r["letter"] not in referenced and r["letter"] not in written_datums:
                datum(r["letter"], 1)          # datums in a frame are written with it
                written_datums.add(r["letter"])
            continue
        on = labels_of(p)
        if not on:
            continue
        if r["kind"] == "dimension" and r.get("coordinate") and len(on) < 2:
            problems.append(f"{p.Label}: a coordinate dimension without an origin face has no "
                            "AP242 form in OCCT; not written")
            continue
        if r["kind"] == "dimension":
            lab = dimtol.AddDimension()
            d = X.XCAFDimTolObjects_DimensionObject()
            d.SetType(getattr(X, "XCAFDimTolObjects_DimensionType_" + r["type"]))
            d.SetValue(abs(float(r["nominal"])) if r.get("coordinate") else float(r["nominal"]))
            upper, lower = r["upper"], r["lower"]
            if upper is None and r.get("general") is not None:
                upper, lower = r["general"]     # ISO 2768 limits, written as an individual tolerance
            if upper is not None:
                d.SetUpperTolValue(float(upper))
                # OCCT takes the lower tolerance as the size below nominal and writes its negative as the
                # TOLERANCE_VALUE lower bound (measured: -0.1 given became +0.1 in the file)
                d.SetLowerTolValue(-float(lower))
            for text in r.get("descriptions", []):
                d.AddDescription(TCollection_HAsciiString(text), TCollection_HAsciiString("NXStyle PMI"))
            try:        # graphical placement: where the label sits (OCCT writes the point)
                from OCC.Core.gp import gp_Pnt
                at = p.Anchor + p.LabelOffset
                d.SetPoint(gp_Pnt(at.x, at.y, at.z))
            except Exception:
                pass
            if r["fit"]:
                letter, grade, kind = r["fit"]
                variance = getattr(X, "XCAFDimTolObjects_DimensionFormVariance_" + letter.upper(), None)
                if variance is None:
                    problems.append(f"{p.Label}: OCCT has no form variance {letter}; class not written")
                else:
                    d.SetClassOfTolerance(kind == "hole", variance,
                                          getattr(X, f"XCAFDimTolObjects_DimensionGrade_IT{grade}"))
                    fits.append(r["fit"] + (r["nominal"],))  # nominal ties the entity to its dimension
            XCAFDoc_Dimension.Set(lab).SetObject(d)
            if r["size"] and len(on) == 1:
                dimtol.SetDimension(on[0], lab)
            elif r["size"] or len(on) == 1:
                # a coordinate dimension locates one feature along its direction
                dimtol.SetDimension(seq(on), TDF_LabelSequence(), lab)
            elif len(on) >= 2:
                dimtol.SetDimension(seq(on[:1]), seq(on[1:2]), lab)
            else:
                problems.append(f"{p.Label}: a distance needs two faces")
        else:
            for row in [r] + ([dict(r, **r["lower"])] if r.get("lower") else []):
                lab = dimtol.AddGeomTolerance()
                TDataStd_Integer.Set(lab.FindChild(GT_TYPE), int(getattr(X, "XCAFDimTolObjects_GeomToleranceType_"
                                                                           + row["type"])))
                if row["diameter"]:
                    TDataStd_Integer.Set(lab.FindChild(GT_TYPE_OF_VALUE),
                                         int(X.XCAFDimTolObjects_GeomToleranceTypeValue_Diameter))
                TDataStd_Real.Set(lab.FindChild(GT_VALUE), float(row["value"]))
                mat = {"M": X.XCAFDimTolObjects_GeomToleranceMatReqModif_M,
                       "L": X.XCAFDimTolObjects_GeomToleranceMatReqModif_L}.get(
                    row["material"], X.XCAFDimTolObjects_GeomToleranceMatReqModif_None)
                TDataStd_Integer.Set(lab.FindChild(GT_MATERIAL), int(mat))
                if row is r and r.get("projected_height"):
                    # OCCT writes this as a runout zone definition; inject_projected_zones turns it
                    # into PROJECTED_ZONE_DEFINITION with the height as its projection length
                    TDataStd_Integer.Set(lab.FindChild(GT_ZONE),
                                         int(X.XCAFDimTolObjects_GeomToleranceZoneModif_Projected))
                    TDataStd_Real.Set(lab.FindChild(GT_ZONE + 1), float(r["projected_height"]))
                    projected.append(float(r["projected_height"]))
                else:
                    TDataStd_Integer.Set(lab.FindChild(GT_ZONE),
                                         int(X.XCAFDimTolObjects_GeomToleranceZoneModif_None))
                if row is r and r.get("modifiers"):
                    arr = TDataStd_IntegerArray.Set(lab.FindChild(GT_MODIFIERS), 1, len(r["modifiers"]))
                    for i, m in enumerate(r["modifiers"], 1):
                        arr.SetValue(i, int(getattr(X, "XCAFDimTolObjects_GeomToleranceModif_"
                                                    + FRAME_MODIFIER_TYPES[m])))
                dimtol.SetGeomTolerance(seq(on), lab)
                for letter, position, material in row["datums"]:
                    dl = datum(letter, position, material, letter in row.get("translation", []))
                    if dl is not None:
                        dimtol.SetDatumToGeomTol(dl, lab)

    w = STEPCAFControl_Writer()
    w.SetDimTolMode(True)
    w.SetNameMode(True)
    w.SetColorMode(True)
    if not w.Transfer(doc):
        raise RuntimeError("OpenCASCADE could not transfer the model to STEP")
    if w.Write(path) != IFSelect_RetDone:
        raise RuntimeError(f"OpenCASCADE could not write {path}")
    with open(path, encoding="latin-1") as f:
        text = f.read()
    if "NUL REF" in text:
        problems.append("the STEP file has null references: a PMI attachment did not reach the model")
    text, _ = fix_limits_and_fits(text, fits)
    for inject, items, what in ((inject_projected_zones, projected, "projected tolerance zone"),
                                (inject_datum_targets, targets, "datum target")):
        if items:
            text, done = inject(text, items)
            if done != len(items):
                problems.append(f"the {what} entities could not be injected into the STEP file "
                                f"({done} of {len(items)}); not written")
    if fits and summary(text)["fits"] != sorted(f"{letter}{grade}" for letter, grade, _k, _n in fits):
        problems.append("the LIMITS_AND_FITS classes in the file do not match the annotations' "
                        "ISO 286 classes (the repair declined rather than guess)")
    with open(path, "w", encoding="latin-1", newline="") as f:
        f.write(text)
    return summary(text), problems


# ------------------------------------------------------------------ reading (the other direction)
GEOM_NAMES = {v: k for k, v in GEOM_TYPES.items()}
GEOM_NAMES["Coaxiality"] = "concentricity"          # ISO's coaxiality uses the concentricity symbol here
MATERIAL_NAMES = {"M": "MMC", "L": "LMC", "": "None"}


def pmi_values(record):
    """The PMI object's properties (pmi_ui.create keyword arguments) for a record read from a file:

      {"kind": "dimension", "type": "Size_Diameter", "upper", "lower", "fit": (letter, grade, kind) or None}
      {"kind": "fcf", "type": "Position", "value", "diameter", "material": "M"/"L"/"",
       "datums": [(letter, precedence, material)]}
      {"kind": "datum", "letter"}
    Returns (PMI type, properties), or (None, reason) for what NXStyle's PMI cannot hold."""
    k = record["kind"]
    if k == "datum":
        return "Datum Feature", {"Letter": record["letter"]}
    if k == "dimension":
        t = record["type"]
        dim = "Diameter" if t == "Size_Diameter" else "Radius" if t == "Size_Radius" else \
            "Angle" if t == "Location_Angular" else "Coordinate" if t == "Location_Oriented" else \
            "Distance" if t in ("Size_Thickness", "Location_LinearDistance") else None
        if dim is None:
            return None, f"dimension type {t} is not one NXStyle's PMI has"
        values = {"DimensionType": dim}
        for text in record.get("descriptions", []):
            if text.startswith("basic"):
                values["Basic"] = True
            elif "envelope" in text:
                values["Envelope"] = True
            elif text.endswith("X") and text[:-1].isdigit():
                values["Quantity"] = int(text[:-1])
            elif text.startswith("coordinate "):
                parts = text.split()
                if len(parts) > 1 and parts[1] in ("X", "Y", "Z"):
                    values["Axis"] = parts[1]
                if " from " in text:
                    values["Origin"] = text.split(" from ", 1)[1]
        if record.get("fit"):
            letter, grade, kind = record["fit"]
            values["Fit"] = f"{letter.upper() if kind == 'hole' else letter.lower()}{grade}"
        elif record.get("upper") is not None:
            values["UpperDeviation"] = float(record["upper"])
            values["LowerDeviation"] = -float(record["lower"])          # stored as a magnitude below nominal
        return "Dimension", values
    if k == "fcf":
        name = GEOM_NAMES.get(record["type"])
        if name is None:
            return None, f"tolerance type {record['type']} is not one NXStyle's PMI has"
        refs = []
        for entry in sorted(record.get("datums", []), key=lambda d: d[1]):
            letter, mat = entry[0], entry[2]
            ref = f"{letter}({mat})" if mat else letter
            if len(entry) > 3 and entry[3]:
                ref += "(T)"
            refs.append(ref)
        values = {"Characteristic": name.title(), "Tolerance": float(record["value"]),
                  "ZoneDiameter": bool(record.get("diameter")),
                  "MaterialCondition": MATERIAL_NAMES.get(record.get("material", ""), "None"),
                  "DatumReferences": refs}
        mods = [m for m in record.get("modifiers", []) if m in FRAME_MODIFIER_TYPES]
        if record.get("projected_height"):
            mods.append("P")
            values["ProjectedHeight"] = float(record["projected_height"])
        if record.get("unequal_offset") is not None:
            mods.append("UZ")
            values["UnequalOffset"] = float(record["unequal_offset"])
        if mods:
            values["FrameModifiers"] = [m for m in ("P", "F", "T", "CZ", "SZ", "UZ") if m in mods]
        return "Feature Control Frame", values
    return None, f"unknown record {k}"


def read(path):
    """Model and semantic PMI of an AP242 file (OCCT's reader in GDT mode).

    Returns {"shapes": [(name, OCC shape)], "records": [record with "faces": [(shape index, "FaceN"), ...] and,
    for a distance, "faces2"], "problems": [...]}; records as pmi_values() takes them."""
    from OCC.Core.STEPCAFControl import STEPCAFControl_Reader
    from OCC.Core.TDF import TDF_AttributeIterator, TDF_LabelSequence
    from OCC.Core.TDataStd import TDataStd_Integer, TDataStd_Real
    from OCC.Core.TDocStd import TDocStd_Document
    from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCC.Core.TopExp import topexp
    from OCC.Core.TopTools import TopTools_IndexedMapOfShape
    from OCC.Core.XCAFDoc import XCAFDoc_Datum, XCAFDoc_Dimension, XCAFDoc_DocumentTool
    import OCC.Core.XCAFDimTolObjects as X

    def names(prefix):
        return {int(getattr(X, n)): n[len(prefix):] for n in dir(X) if n.startswith(prefix)}
    geom = names("XCAFDimTolObjects_GeomToleranceType_")
    dims = names("XCAFDimTolObjects_DimensionType_")
    variance = names("XCAFDimTolObjects_DimensionFormVariance_")
    grade = {k: v for k, v in names("XCAFDimTolObjects_DimensionGrade_").items()}
    mmb = int(X.XCAFDimTolObjects_DatumSingleModif_MaximumMaterialRequirement)
    lmb = int(X.XCAFDimTolObjects_DatumSingleModif_LeastMaterialRequirement)
    translation = int(X.XCAFDimTolObjects_DatumSingleModif_Translation)
    modifier_names = {int(getattr(X, "XCAFDimTolObjects_GeomToleranceModif_" + v)): k
                      for k, v in FRAME_MODIFIER_TYPES.items()}

    r = STEPCAFControl_Reader()
    r.SetGDTMode(True)
    r.SetNameMode(True)
    doc = TDocStd_Document("pythonocc-xcaf")
    if not r.ReadFile(path):
        raise RuntimeError(f"OpenCASCADE could not read {path}")
    r.Transfer(doc)
    st = XCAFDoc_DocumentTool.ShapeTool(doc.Main())
    dt = XCAFDoc_DocumentTool.DimTolTool(doc.Main())

    def attrs(label):
        """{type name: value} of the label's own attributes."""
        out = {}
        it = TDF_AttributeIterator(label)
        while it.More():
            a = it.Value()
            n = a.DynamicType().Name()
            try:
                if n == "TDataStd_Integer":
                    out[n] = TDataStd_Integer.DownCast(a).Get()
                elif n == "TDataStd_Real":
                    out[n] = TDataStd_Real.DownCast(a).Get()
                elif n == "TDataStd_Name":
                    out[n] = label.GetLabelName()        # pythonocc does not wrap TDataStd_Name.Get()
            except Exception:
                pass
            it.Next()
        return out

    from OCC.Core.TDF import TDF_Label

    def parts_of(lab, loc, out):
        """The simple (part) shapes under a free shape: PMI hang on their faces in the part's own frame,
        and an assembly or a reference places them (loc)."""
        if st.IsAssembly(lab):
            comps = TDF_LabelSequence()
            st.GetComponents(lab, comps)
            for k in range(1, comps.Length() + 1):
                c = comps.Value(k)
                ref = TDF_Label()
                if st.GetReferredShape(c, ref):
                    parts_of(ref, loc.Multiplied(st.GetLocation(c)), out)
            return
        if st.IsReference(lab):
            ref = TDF_Label()
            if st.GetReferredShape(lab, ref):
                parts_of(ref, loc.Multiplied(st.GetLocation(lab)), out)
            return
        out.append((lab, loc))

    from OCC.Core.TopLoc import TopLoc_Location
    free = TDF_LabelSequence()
    st.GetFreeShapes(free)
    leaves = []
    for i in range(1, free.Length() + 1):
        parts_of(free.Value(i), TopLoc_Location(), leaves)
    shapes, maps = [], []
    for i, (lab, loc) in enumerate(leaves, 1):
        s = st.GetShape(lab)                      # in the part's own frame: the PMI's faces are found here
        fmap, emap = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
        topexp.MapShapes(s, TopAbs_FACE, fmap)
        topexp.MapShapes(s, TopAbs_EDGE, emap)
        placed = s.Moved(loc) if not loc.IsIdentity() else s
        shapes.append((attrs(lab).get("TDataStd_Name") or f"Part{i}", placed))
        maps.append((fmap, emap))
    problems = []

    def where(seq):
        out = []
        for k in range(1, seq.Length() + 1):
            s = st.GetShape(seq.Value(k))
            for n, (fmap, emap) in enumerate(maps):
                m, kind = (fmap, "Face") if s.ShapeType() == TopAbs_FACE else (emap, "Edge")
                idx = m.FindIndex(s)
                if idx:
                    out.append((n, f"{kind}{idx}"))
                    break
            else:
                problems.append("a PMI is attached to a shape that is not a face or edge of a part")
        return out

    records = []
    with open(path, encoding="latin-1") as f:
        file_text = f.read()
    written = signed_tolerances(file_text)
    file_summary = summary(file_text)
    q = TDF_LabelSequence()
    dt.GetDatumLabels(q)
    seen = set()
    for i in range(1, q.Length() + 1):
        lab = q.Value(i)
        o = XCAFDoc_Datum.Set(lab).GetObject()
        letter = o.GetName().ToCString() if o.GetName() is not None else ""
        a, b = TDF_LabelSequence(), TDF_LabelSequence()
        dt.GetRefShapeLabel(lab, a, b)
        faces = where(a)
        if letter and faces and letter not in seen:
            seen.add(letter)
            records.append({"kind": "datum", "letter": letter, "faces": faces})
    q = TDF_LabelSequence()
    dt.GetDimensionLabels(q)
    for i in range(1, q.Length() + 1):
        lab = q.Value(i)
        o = XCAFDoc_Dimension.Set(lab).GetObject()
        a, b = TDF_LabelSequence(), TDF_LabelSequence()
        dt.GetRefShapeLabel(lab, a, b)
        rec = {"kind": "dimension", "type": dims.get(int(o.GetType()), str(o.GetType())), "nominal": o.GetValue(),
               "upper": None, "lower": None, "fit": None, "faces": where(a), "faces2": where(b),
               "descriptions": []}
        try:
            rec["descriptions"] = [o.GetDescription(j).ToCString() if hasattr(o.GetDescription(j), "ToCString")
                                   else str(o.GetDescription(j)) for j in range(o.NbDescriptions())]
        except Exception:
            rec["descriptions"] = []
        if o.IsDimWithClassOfTolerance():
            vals = list(o.GetClassOfTolerance())        # pythonocc: (ok, isHole, form variance, grade)
            hole, fv, gr = vals[-3:]
            letter, it_grade = variance.get(int(fv), ""), grade.get(int(gr), "")
            if letter and it_grade.startswith("IT") and it_grade[2:].isdigit():
                rec["fit"] = (letter, int(it_grade[2:]), "hole" if hole else "shaft")
        if o.GetUpperTolValue() or o.GetLowerTolValue():
            up, size = o.GetUpperTolValue(), o.GetLowerTolValue()
            # the reader gives the lower bound's size only: its sign comes from the file itself
            signed = [lo for nom, lo, u in written if abs(nom - rec["nominal"]) < 1e-9 and abs(u - up) < 1e-9
                      and abs(abs(lo) - abs(size)) < 1e-9]
            rec["upper"] = up
            rec["lower"] = signed[0] if len(set(signed)) == 1 else -abs(size)
        records.append(rec)
    q = TDF_LabelSequence()
    dt.GetGeomToleranceLabels(q)
    for i in range(1, q.Length() + 1):
        lab = q.Value(i)
        child = {n: attrs(lab.FindChild(n, False)) for n in (GT_TYPE, GT_TYPE_OF_VALUE, GT_VALUE, GT_MATERIAL)}
        frame_mods = []
        try:
            from OCC.Core.TDataStd import TDataStd_IntegerArray
            arr = TDataStd_IntegerArray.DownCast(lab.FindChild(GT_MODIFIERS, False).FindAttribute(
                TDataStd_IntegerArray.GetID()))
            if arr is not None:
                frame_mods = [modifier_names[int(arr.Value(j))] for j in range(arr.Lower(), arr.Upper() + 1)
                              if int(arr.Value(j)) in modifier_names]
        except Exception:
            frame_mods = []
        a, b = TDF_LabelSequence(), TDF_LabelSequence()
        dt.GetRefShapeLabel(lab, a, b)
        mat = {int(X.XCAFDimTolObjects_GeomToleranceMatReqModif_M): "M",
               int(X.XCAFDimTolObjects_GeomToleranceMatReqModif_L): "L"}.get(
            child[GT_MATERIAL].get("TDataStd_Integer", -1), "")
        refs = TDF_LabelSequence()
        dt.GetDatumWithObjectOfTolerLabels(lab, refs)
        datums = []
        for k in range(1, refs.Length() + 1):
            d = XCAFDoc_Datum.Set(refs.Value(k)).GetObject()
            mods = d.GetModifiers()
            mm = [int(mods.Value(j)) for j in range(1, mods.Length() + 1)] if mods is not None else []
            datums.append((d.GetName().ToCString(), d.GetPosition(),
                           "M" if mmb in mm else "L" if lmb in mm else "", translation in mm))
        records.append({"kind": "fcf", "type": geom.get(child[GT_TYPE].get("TDataStd_Integer", -1), "?"),
                        "value": child[GT_VALUE].get("TDataStd_Real", 0.0),
                        "diameter": child[GT_TYPE_OF_VALUE].get("TDataStd_Integer", 0) ==
                        int(X.XCAFDimTolObjects_GeomToleranceTypeValue_Diameter),
                        "material": mat, "datums": datums, "faces": where(a), "modifiers": frame_mods})
    # frame modifiers / projected height / UZ offset from the file (see file_modifiers)
    from_file = file_modifiers(file_text)
    for rec in records:
        if rec["kind"] != "fcf":
            continue
        entity = ENTITY.get(rec["type"])
        match = next((m for m in from_file if m[0] == entity and m[1] is not None
                      and abs(m[1] - rec["value"]) < 1e-12), None)
        if match is not None:
            from_file.remove(match)
            if match[2]:
                rec["modifiers"] = match[2]
            if match[3]:
                rec["projected_height"] = match[3]
            if match[4] is not None:
                rec["unequal_offset"] = match[4]
    return {"shapes": shapes, "records": records, "problems": problems, "summary": file_summary}


def read_back(path):
    """Counts OCCT's AP242 reader finds in a file: {"datums", "dimensions", "geometric_tolerances"}."""
    from OCC.Core.STEPCAFControl import STEPCAFControl_Reader
    from OCC.Core.TDF import TDF_LabelSequence
    from OCC.Core.TDocStd import TDocStd_Document
    from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool

    r = STEPCAFControl_Reader()
    r.SetGDTMode(True)
    doc = TDocStd_Document("pythonocc-xcaf")
    r.ReadFile(path)
    r.Transfer(doc)
    tool = XCAFDoc_DocumentTool.DimTolTool(doc.Main())
    out = {}
    for key, get in (("datums", tool.GetDatumLabels), ("dimensions", tool.GetDimensionLabels),
                     ("geometric_tolerances", tool.GetGeomToleranceLabels)):
        q = TDF_LabelSequence()
        get(q)
        out[key] = q.Length()
    return out
